"""Cross-repository application and deployment candidates."""

import re
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import PurePosixPath

from .integration_sources import token


def _string(value):
    if value and value.kind == "literal" and value.state == "true" and isinstance(value.value, str):
        return value.value
    return ""


def _server(value):
    """Only endpoint attributes imply an address. A bare database Ref is an identifier."""
    if (
        value
        and value.kind == "resource_attribute"
        and value.state == "true"
        and value.value.attribute
        in {
            "Endpoint.Address",
            "PrimaryEndPoint.Address",
            "ReaderEndPoint.Address",
            "RedisEndpoint.Address",
            "Endpoint",
            "ReadEndpoint.Address",
            "DNSName",
            "ApiEndpoint",
            "DomainEndpoint",
            "CollectionEndpoint",
            "collection_endpoint",
            "address",
            "endpoint",
            "dns_name",
            "api_endpoint",
        }
    ):
        return value.value.resource_id
    return None


def startup_hints(node, script, line):
    """Only inspect selected startup text. Never keep a clone URL or command body."""
    if node.get("state") != "true":
        return
    from .app_deployment import startup_images

    if images := startup_images(script, line):
        node.setdefault("_app_hints", {}).setdefault("images", {}).update(images)
    frameworks = []
    if re.search(r"(?m)^\s*(?:sudo\s+)?(?:/\S*/)?wp\s+core\s+(?:download|config)\b", script):
        frameworks.append("WordPress")
    if re.search(
        r"(?m)^\s*(?:wget|curl)\s+[^\r\n]*\bmoodle\.(?:tgz|tar\.gz)\b", script
    ) and re.search(r"(?m)^\s*tar\s+[^\r\n]*\bmoodle\.(?:tgz|tar\.gz)\b", script):
        frameworks.append("Moodle")
    for framework in frameworks:
        node.setdefault("_app_hints", {}).setdefault("installs", {})[framework] = line
    for match in re.finditer(
        r"(?m)^\s*(?:sudo\s+)?git\s+clone\s+https://[\w.-]+/(?:[\w.-]+/)*([\w.-]+)(?=\s|$)",
        script,
    ):
        name = match[1].removesuffix(".git")
        node.setdefault("_app_hints", {}).setdefault("clones", {})[token(name)] = line


def infrastructure_hints(graph, result):
    """Extract sanitized selectors from the in-memory IaC model before publication."""
    for key, resource in graph.resources.items():
        node = result["nodes"][key]
        if node.get("state") != "true":
            continue
        kind = node["type"]
        props = resource.evaluated_properties
        facts: dict = {}
        engine = _string(props.property("Engine") or props.property("engine")).lower()
        if engine and kind.startswith(("AWS::RDS::", "AWS::ElastiCache::")):
            facts["engine"] = (
                engine
                if engine in {"postgres", "aurora-postgresql", "redis", "valkey"}
                else "other"
            )
        name_keys = {
            "AWS::S3::Bucket": ("BucketName", "bucket"),
            "AWS::DynamoDB::Table": ("TableName", "name"),
            "AWS::SQS::Queue": ("QueueName", "name"),
        }
        for prop in name_keys.get(kind, ()):
            if literal := _string(props.property(prop)):
                facts["physical_token"] = token(literal)
        if kind == "AWS::Lambda::Function":
            handler = props.property("Handler") or props.property("handler")
            runtime = props.property("Runtime") or props.property("runtime")
            language = re.match(r"^(python|nodejs)", _string(runtime))
            if matched := re.fullmatch(r"([A-Za-z_][\w./-]*)\.([A-Za-z_]\w*)", _string(handler)):
                facts["handler"] = (
                    token(matched[1].replace(".", "/")),
                    token(matched[2]),
                    handler.source.line if handler.source else None,
                    language[1] if language else "unknown" if runtime else None,
                )
            environment = props.property("Environment") or props.property("environment")
            if environment and environment.kind == "array" and len(environment.value) == 1:
                environment = environment.value[0]
            if environment:
                variables = environment.property("Variables") or environment.property("variables")
                if variables and variables.kind == "object":
                    facts["provided"] = {
                        token(name): (_server(value), value.source.line if value.source else None)
                        for name, value in variables.value.items()
                        if not re.search("pass|secret|token|key|credential", name, re.IGNORECASE)
                        and value.kind not in {"redacted", "unknown"}
                        and value.state == "true"
                    }
        elif kind == "AWS::ECS::TaskDefinition":
            containers = props.property("ContainerDefinitions")
            if containers and containers.kind == "array":
                for container in containers.value:
                    image = container.property("Image")
                    if image and _string(image):
                        facts.setdefault("images", {})[token(_string(image))] = (
                            image.source.line if image.source else None
                        )
                        environment = container.property("Environment")
                        variables = {}
                        facts.setdefault("container_env", {}).setdefault(
                            token(_string(image)), []
                        ).append(variables)
                        if environment and environment.kind == "array":
                            for binding in environment.value:
                                name = _string(binding.property("Name"))
                                value = binding.property("Value")
                                if not name or re.search(
                                    "pass|secret|token|key|credential", name, re.IGNORECASE
                                ):
                                    continue
                                selector = token(name)
                                if (
                                    selector in variables
                                    or not value
                                    or value.state != "true"
                                    or value.kind != "resource_attribute"
                                ):
                                    variables[selector] = None
                                    continue
                                target = value.value.resource_id
                                resource_type = result["nodes"].get(target, {}).get("type", "")
                                if resource_type.startswith(
                                    ("AWS::RDS::", "AWS::DocDB::", "AWS::ElastiCache::")
                                ):
                                    target = _server(value)
                                elif value.value.attribute is not None and not (
                                    value.value.attribute == "Arn"
                                    and resource_type
                                    in {
                                        "AWS::Lambda::Function",
                                        "AWS::SNS::Topic",
                                        "AWS::StepFunctions::StateMachine",
                                    }
                                ):
                                    target = None
                                variables[selector] = target
        elif kind == "AWS::Route53::RecordSet":
            target = props.property("AliasTarget")
            records = props.property("ResourceRecords")
            if target:
                facts["server"] = _server(target.property("DNSName"))
            elif records and records.kind == "array" and len(records.value) == 1:
                facts["server"] = _server(records.value[0])
        elif kind in {"AWS::ApiGateway::BasePathMapping", "AWS::ApiGatewayV2::ApiMapping"}:
            domain = props.property("DomainName")
            api = props.property("RestApiId") or props.property("ApiId")
            if domain and api and domain.kind == api.kind == "resource_attribute":
                facts["domain"] = domain.value.resource_id
                # A host hash proves no path prefix. A non-root mapping can
                # also shadow the default route, so keep it as ambiguous.
                prefix = props.property("BasePath") or props.property("ApiMappingKey")
                facts["api"] = api.value.resource_id if prefix is None else None
        if facts:
            node["_app_hints"] = facts


@dataclass
class _Candidates:
    """Retain all matches until uniqueness can be checked across repositories."""

    roles: dict[str, set[str]] = field(default_factory=lambda: defaultdict(set))
    frameworks: dict[str, dict[str, list[str]]] = field(
        default_factory=lambda: defaultdict(lambda: defaultdict(list))
    )
    sources: dict[str, list[str]] = field(default_factory=lambda: defaultdict(list))
    handlers: dict[tuple[str, str, str | None], list[dict]] = field(
        default_factory=lambda: defaultdict(list)
    )
    libraries: dict[str, list[dict]] = field(default_factory=lambda: defaultdict(list))
    builds: dict[str, list[tuple[str, dict]]] = field(default_factory=lambda: defaultdict(list))
    mappings: dict[str, list[tuple[str, str | None]]] = field(
        default_factory=lambda: defaultdict(list)
    )


def _index_candidates(nodes, facts, repo, site) -> _Candidates:
    index = _Candidates()
    for key, n in nodes.items():
        kind = n["type"]
        current = repo(key)
        info = facts.get(key, {})
        if kind.startswith(("AWS::", "aws_")):
            index.roles[current].add("infrastructure")
        elif kind.startswith(("CI::Docker::", "CI::GitHub::", "CI::Kubernetes::", "CI::Script::")):
            index.roles[current].add("delivery")
        elif kind.startswith("CI::Code::"):
            index.roles[current].add("application")
            index.sources[token(current)].append(key)
            if n.get("framework"):
                index.frameworks[n["framework"]][current].append(key)
            file = n["source"]["template"]
            relative = file.partition("/")[2] if n.get("repository") else file
            module = token(str(PurePosixPath(relative).with_suffix("")))
            language = {".py": "python", ".js": "nodejs", ".ts": "nodejs"}.get(
                PurePosixPath(relative).suffix.lower()
            )
            if language:
                for symbol, line in info.get("functions", {}).items():
                    index.handlers[module, symbol, language].append(site(key, line))
                    index.handlers[module, symbol, None].append(site(key, line))
            for symbol, line in info.get("wrappers", {}).items():
                index.libraries[symbol].append(site(key, line))
        for build in info.get("builds", ()):
            file = (current + "/" if n.get("repository") else "") + build["template"]
            index.builds[build["image"]].append((key, site(key, build["line"], file)))
        if "domain" in info:
            index.mappings[info["domain"]].append((key, info["api"]))

    return index


def _backend_operation(nodes, source, target) -> str | None:
    if (
        target not in nodes
        or nodes[target].get("state") != "true"
        or nodes[target].get("tf_instances") == []
    ):
        return None
    kind = nodes[target]["type"]
    if kind in {
        "AWS::RDS::DBInstance",
        "AWS::RDS::DBCluster",
        "AWS::RDS::DBProxy",
        "AWS::DocDB::DBCluster",
    }:
        operation = "DATABASE"
    elif kind in {
        "AWS::ElasticLoadBalancingV2::LoadBalancer",
        "AWS::ApiGateway::RestApi",
        "AWS::ApiGatewayV2::Api",
        "AWS::OpenSearchService::Domain",
        "AWS::OpenSearchServerless::Collection",
    }:
        operation = "HTTP"
    else:
        return None
    source_type = nodes[source["node"]]["type"]
    if source_type.startswith("CI::Endpoint::") and source_type != "CI::Endpoint::" + (
        "DB" if operation == "DATABASE" else "HTTP"
    ):
        return None
    return operation


def _link_handler(key, info, index: _Candidates, facts, bound, site, link, backend):
    module, symbol, line, runtime = info["handler"]
    candidates = index.handlers[module, symbol, runtime]
    if len(candidates) == 1:
        source = candidates[0]
        # A verified SDK operation already ties the file to this Lambda.
        # Keep newly identified backends without doubling the resource count.
        existing = (key, source["template"]) in bound
        if not existing:
            link("DEPLOYMENT", "handler", source, site(key, line))
        env = facts[source["node"]].get("env", {})
        for name, where in {**env.get("", {}), **env.get(symbol, {})}.items():
            if name in info.get("provided", {}):
                target, decl = info["provided"][name]
                read = site(source["node"], where)
                if not existing:
                    link("ENV", "lambda_env", read, site(key, decl))
                backend(read, target, [site(key, decl)])


def _link_deployments(key, info, index: _Candidates, nodes, repo, site, link):
    for image, line in info.get("images", {}).items():
        if len(index.builds[image]) == 1:
            stage, command = index.builds[image][0]
            link("DEPLOYMENT", "container_image", site(stage), site(key, line), [command])
    for framework, line in info.get("installs", {}).items():
        matches = index.frameworks[framework]
        if len(matches) == 1:
            group = next(iter(matches.values()))
            anchor = min(group, key=lambda i: nodes[i]["source"]["template"])
            link("DEPLOYMENT", "framework_install", site(anchor), site(key, line))
    for name, line in info.get("clones", {}).items():
        if index.sources[name]:
            # The checkout targets a repository. Give the reviewer one
            # deterministic file in it rather than treating every file as a deployment.
            anchor = min(index.sources[name], key=lambda i: nodes[i]["source"]["template"])
            link("DEPLOYMENT", "git_clone", site(anchor), site(key, line))
    for symbol, line in info.get("calls", {}).items():
        if len(index.libraries[symbol]) == 1:
            definition = index.libraries[symbol][0]
            index.roles[repo(definition["node"])].add("library")
            link("WRAPPER", "import_call", site(key, line), definition)


def integrate(graph):
    """Resolve only unambiguous candidates after the whole workspace is available."""
    nodes = graph["nodes"]
    facts = {}
    for k, n in nodes.items():
        hints = n.pop("_app_hints", None)
        if hints and n.get("tf_instances") != []:
            facts[k] = hints
    emitted: set[tuple[str, str, str]] = set()
    bound = {(op["from"], op["source"]["file"]) for op in graph.get("code_operations", ())}

    def repo(key):
        return nodes[key].get(
            "repository", graph["metadata"].get("scope", {}).get("repository", "main")
        )

    def site(key, line=None, template=None):
        source = nodes[key]["source"]
        return {
            "node": key,
            "template": template or source["template"],
            "line": line or source.get("line"),
        }

    def link(kind, rule, a, b, via=()):
        key = (kind, a["node"], b["node"])
        if key in emitted or key[1] == key[2]:
            return
        emitted.add(key)
        graph["edges"].append(
            {
                "id": "app-" + token(repr(key))[:24],
                "kind": "APP_" + kind,
                "status": "conditional",
                "rule_id": "app." + rule,
                "origin": "automatic",
                "source_id": key[1],
                "target_id": key[2],
                "operation": None,
                "evidence_ids": [],
                "evidence_sites": [a, *via, b],
            }
        )

    def backend(source, target, via):
        operation = _backend_operation(nodes, source, target)
        if not operation:
            return
        link(operation, "endpoint", source, site(target), via)

    index = _index_candidates(nodes, facts, repo, site)
    roles = index.roles
    for key, info in facts.items():
        if "handler" in info:
            _link_handler(key, info, index, facts, bound, site, link, backend)
        _link_deployments(key, info, index, nodes, repo, site, link)

    for edge in list(graph["edges"]):
        if edge["kind"] != "SERVICE_DNS":
            continue
        source, alias = edge["source_id"], edge["target_id"]
        file = PurePosixPath(nodes[source]["source"]["template"]).name
        if file in {"wp-config-sample.php", "config-dist.php"}:
            continue
        backend(site(source), facts.get(alias, {}).get("server"), [site(alias)])
        if len(index.mappings[alias]) == 1:
            record, target = index.mappings[alias][0]
            backend(site(source), target, [site(alias), site(record)])
    related = {e[k] for e in graph["edges"] for k in ("source_id", "target_id")}
    for key in facts:
        # Candidate-only files in a mixed repository must participate in the
        # uniqueness check, but should not become unrelated diagram resources.
        if (
            key not in related
            and nodes[key]["type"] == "CI::Code::Source"
            and "infrastructure" in roles[repo(key)]
            and "framework" not in nodes[key]
        ):
            del nodes[key]
    from .application import assemble

    assemble(graph, facts, roles)
    if "repositories" in graph["metadata"]:
        graph["metadata"]["repository_roles"] = {
            key: sorted(group) for key, group in sorted(roles.items())
        }
