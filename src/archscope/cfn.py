"""Local CloudFormation evaluation. Never fetch a URL embedded in a template."""

import re
from dataclasses import replace
from urllib.parse import urlsplit

from template_diagram_generator.expressions import literal
from template_diagram_generator.loader import TemplateLoader
from template_diagram_generator.models import ReferenceKind, ResolvedValue, ValueKind
from template_diagram_generator.resolver import ResolveError, ResolveOptions, _Resolver

from .cfn_expressions import StaticExpressions, index_nested_exports, matching_scope
from .cfn_hints import HintText, dynamic_names, init_commands, startup_reads


def fields(n):
    return n.mapping() or {} if n else {}


def normalize(node):
    if node.mapping() is not None:
        children = {k: normalize(v) for k, v in fields(node).items()}
        # String/Number parameters are represented as strings by the pinned resolver.
        eq = children.get("Fn::Equals")
        if (
            eq
            and eq.sequence()
            and len(eq.value) == 2
            and any("Ref" in fields(x) for x in eq.value)
        ):
            children["Fn::Equals"] = replace(
                eq,
                value=tuple(
                    replace(x, value=str(x.value).lower())
                    if type(x.value) in (bool, int, float)
                    else x
                    for x in eq.value
                ),
            )
        return replace(node, value=children)
    if node.sequence() is not None:
        return replace(node, value=tuple(normalize(x) for x in node.value))
    return node


class Loader(TemplateLoader):
    def __init__(self):
        super().__init__()
        self.docs = {}
        self.conditions = {}
        self.pseudo = {}

    def _load_yaml(self, text, source):
        from .iac_cache import template

        return template("yaml", self.max_nodes, text, source, super()._load_yaml)

    def _load_json(self, text, source):
        from .iac_cache import template

        return template("json", self.max_nodes, text, source, super()._load_json)

    def load(self, path, *, source_name=None):
        if path not in self.docs:
            doc = super().load(path, source_name=source_name)
            self.docs[path] = replace(doc, root=normalize(doc.root))
        return self.docs[path]


def local_template(base, parent, url):
    if not isinstance(url, str) or not url.startswith(("https://", "s3://")):
        return None
    try:
        parsed = urlsplit(url)
    except ValueError:
        return None
    if (
        parsed.query
        or parsed.fragment
        or not re.fullmatch(r"/[\w./-]+\.ya?ml|/[\w./-]+\.json", parsed.path)
    ):
        return None
    if parsed.scheme == "https":
        if not re.fullmatch(
            r"(?:[a-z0-9.-]+\.)?s3(?:[.-][a-z0-9-]+)?\.amazonaws\.com(?:\.cn)?", parsed.netloc
        ):
            return None
    elif not re.fullmatch(r"[a-z0-9.-]+", parsed.netloc):
        return None
    parts = parsed.path[1:].split("/")
    if any(x in ("", ".", "..") for x in parts):
        return None
    from .analysis_cache import observe_input_candidate

    for n in range(min(len(parts), 16), 0, -1):
        matches = set()
        for directory in (parent, base):
            path = directory.joinpath(*parts[-n:])
            observe_input_candidate(base, path)
            if path.is_file() and not path.is_symlink() and path.resolve().is_relative_to(base):
                matches.add(path.resolve().relative_to(base))
        if matches:
            return next(iter(matches)) if len(matches) == 1 else None
    return None


def sensitive_parameter(name):
    return bool(
        re.search(
            r"secret|password|passwd|token|privatekey|accesskey|apikey|credential",
            name,
            re.IGNORECASE,
        )
    )


def supported_type(kind):
    if not isinstance(kind, str):
        return False
    if kind in ("String", "Number", "CommaDelimitedList", "List<Number>"):
        return True
    scalar = kind[5:-1] if kind.startswith("List<") and kind.endswith(">") else kind
    return bool(re.fullmatch(r"AWS::(?:EC2|Route53)::[A-Za-z0-9:]+", scalar))


def valid_parameter(field, value):
    if not isinstance(value, str) or len(value) > 1024 or not supported_type(field["type"]):
        return False
    is_list = field["type"] == "CommaDelimitedList" or field["type"].startswith("List<")
    parts = [part.strip() for part in value.split(",")] if is_list else [value]
    if field["choices"] and any(part not in field["choices"] for part in parts):
        return False
    if field["type"] in ("Number", "List<Number>"):
        return all(re.fullmatch(r"-?\d+(?:\.\d+)?", part) for part in parts)
    return True


def descriptors(doc):
    result = {}
    for key, param in fields(fields(doc.root).get("Parameters")).items():
        d = fields(param)
        if ("NoEcho" in d and str(d["NoEcho"].value).lower() != "false") or sensitive_parameter(
            key
        ):
            continue
        if "Type" not in d or not supported_type(d["Type"].value):
            continue
        choices = d.get("AllowedValues")
        allowed = (
            [
                str(x.value).lower() if type(x.value) is bool else str(x.value)
                for x in (choices.sequence() or ())
            ]
            if choices
            else []
        )
        result[key] = {"type": d["Type"].value, "required": "Default" not in d, "choices": allowed}
    return result


class StackResolver(_Resolver):
    """The pinned resolver only accepts overrides on roots. Keep sibling instances distinct."""

    def __init__(self, options, loader, overrides, exporter_ids=()):
        super().__init__(options, loader)
        self.overrides = overrides
        self.exporter_ids = exporter_ids
        self.evaluator = StaticExpressions(self)

    def _index_exports(self):
        super()._index_exports()
        index_nested_exports(self, self.exporter_ids)

    def import_value(self, site, source, name):
        root = self.scopes[site.stack_id.partition("/")[0]].root_input
        scope_id = site.stack_id
        while "/" in scope_id:
            if not matching_scope(root, self.overrides.get(scope_id, {})):
                self.issue("IMPORT_SCOPE_UNKNOWN", "Inconsistent stack scope.", site, source)
                return self._record_reference(
                    site,
                    source,
                    ReferenceKind.IMPORT_VALUE,
                    None,
                    None,
                    ResolvedValue(
                        ValueKind.UNKNOWN,
                        state=site.state,
                        reference_ids=name.reference_ids,
                        reason="IMPORT_SCOPE_UNKNOWN",
                    ),
                )
            scope_id = scope_id.rpartition("/")[0]
        return super().import_value(site, source, name)

    def _parameter_value(self, scope, name, declaration, site):
        # Apply the same boundary as the settings form to nested inputs and defaults.
        if sensitive_parameter(name):
            return ResolvedValue(ValueKind.REDACTED, state=site.state, reason="SENSITIVE_PARAMETER")
        return super()._parameter_value(scope, name, declaration, site)

    def _passed_parameter(self, scope, name):
        if scope.parent_id:
            values = self.overrides.get(scope.id, {}).get("parameters", {})
            if name in values:
                return literal(values[name], scope.state)
        return super()._passed_parameter(scope, name)

    def _target(self, scope, name, kind, attribute, site, source):
        if (
            scope.parent_id
            and attribute is None
            and kind not in (ReferenceKind.CONDITION, ReferenceKind.DEPENDS_ON)
        ):
            key = {
                "AWS::StackName": "stack_name",
                "AWS::Region": "region",
                "AWS::AccountId": "account_id",
            }.get(name)
            if key and (value := self.overrides.get(scope.id, {}).get(key)):
                return name, literal(value)
        return super()._target(scope, name, kind, attribute, site, source)


def _stack_name(name: str | None) -> str | None:
    if name is not None and (
        not isinstance(name, str) or not re.fullmatch(r"[a-zA-Z][a-zA-Z0-9-]{0,127}", name)
    ):
        raise ValueError("stack_name")
    return name


def evaluate(base, roots, inputs):
    loader = Loader()
    configured = []
    schema = {}
    for root in roots:
        doc = loader.load(root.template, source_name=root.template.relative_to(base).as_posix())
        params = descriptors(doc)
        item = inputs.get(root.id, {})
        region = item.get("region") or None
        if region and not re.fullmatch(r"[a-z]{2}(?:-[a-z]+)+-\d+", region):
            raise ValueError("region")
        values = item.get("parameters", {})
        if not isinstance(values, dict) or len(values) > 200:
            raise ValueError("parameters")
        for name, value in values.items():
            if name not in params or not valid_parameter(params[name], value):
                raise ValueError("parameter")
        account = item.get("account_id")
        if account is not None and (
            not isinstance(account, str) or not re.fullmatch(r"[0-9]{12}", account)
        ):
            raise ValueError("account_id")
        name = item.get("stack_name")
        configured.append(
            replace(
                root,
                region=region,
                account_id=account,
                parameters=values,
                stack_name=_stack_name(name if name is not None else root.stack_name),
            )
        )
        schema[root.id] = {
            "file": root.template.relative_to(base).as_posix(),
            "region": region,
            "fields": params,
            "children": {},
        }
    paths = {}
    exporters = set()
    for _ in range(25):
        resolver = StackResolver(
            ResolveOptions(base, nested_stack_paths=paths), loader, inputs, exporters
        )
        graph = resolver.run(configured)
        previous = paths, exporters
        paths = {}
        exporters = set()
        has_imports = any(r.kind == ReferenceKind.IMPORT_VALUE for r in graph.references.values())
        # Validate against the actual file, including when a parent condition or URL changed.
        for key, scope in resolver.scopes.items():
            if (
                has_imports
                and scope.parent_id
                and any("Export" in fields(value) for value in scope.outputs.values())
            ):
                exporters.add(key)
            if scope.parent_id and key in inputs:
                params = descriptors(loader.docs[scope.path])
                for name, value in inputs[key].get("parameters", {}).items():
                    if name not in params or not valid_parameter(params[name], value):
                        raise ValueError("nested parameter")
        for r in graph.resources.values():
            if r.type != "AWS::CloudFormation::Stack" or r.condition_state == "false":
                continue
            key = r.stack_id + "/" + r.logical_id
            url = r.evaluated_properties.property("TemplateURL")
            if not url or url.kind != "literal":
                continue
            mapped = local_template(base, (base / r.source.template).parent, url.value)
            if mapped:
                paths[key] = mapped
        if previous == (paths, exporters):
            break
    else:
        raise ResolveError("Nested stack bindings did not stabilize")
    for key, scope in resolver.scopes.items():
        root = resolver.scopes[key.partition("/")[0]].root_input
        custom = inputs.get(key, {})
        loader.pseudo[key] = {
            "AWS::Region": custom.get("region") or root.region,
            "AWS::AccountId": custom.get("account_id") or root.account_id,
            "AWS::StackName": _stack_name(custom.get("stack_name"))
            if scope.parent_id
            else root.stack_name,
        }
        loader.conditions[key] = {
            name: symbol.value
            for name in scope.conditions
            if (symbol := resolver.symbols.get((key, "condition", name)))
            and symbol.kind == "literal"
            and type(symbol.value) is bool
        }
        if scope.parent_id:
            template = {
                "file": scope.path.relative_to(base).as_posix(),
                "fields": descriptors(loader.docs[scope.path]),
                "region": loader.pseudo[key]["AWS::Region"],
            }
            schema[key.partition("/")[0]]["children"][key] = template
        else:
            template = schema[key]
        # Only record the explicit name of this instance, never its other inputs.
        if stack_name := loader.pseudo[key]["AWS::StackName"]:
            template["stack_name"] = stack_name
    return graph, schema, {k: v.as_posix() for k, v in paths.items()}, loader


def bootstrap(base, graph, loader, result):
    """Emit conservative startup hints, never command text or resolved parameter values."""
    import collections
    import hashlib

    from .integration import startup_hints

    refs = collections.defaultdict(list)
    for ref in graph.references.values():
        if ref.status not in ("resolved", "conditional") or len(ref.resolved_target_ids) != 1:
            continue
        if "UserData" in ref.path:
            refs[ref.source_entity].append(ref)
    ssm = collections.defaultdict(list)
    secrets = collections.defaultdict(list)
    parameter_names = collections.defaultdict(dict)

    def deployment(stack_id):
        # Keep a whole branch separate after an account or region override,
        # including grandchildren which inherit the root's pseudo parameters.
        scope = loader.pseudo[stack_id]
        while "/" in stack_id:
            parent = stack_id.rpartition("/")[0]
            if any(scope[k] != loader.pseudo[parent][k] for k in ("AWS::AccountId", "AWS::Region")):
                break
            stack_id = parent
        return stack_id

    boundaries = {key: deployment(key) for key in loader.pseudo}
    for r in graph.resources.values():
        if (
            r.type in {"AWS::SSM::Parameter", "AWS::SecretsManager::Secret"}
            and r.condition_state != "false"
        ):
            name = r.evaluated_properties.property("Name")
            if name and name.kind == "literal" and isinstance(name.value, str):
                store = ssm if r.type == "AWS::SSM::Parameter" else secrets
                store[boundaries[r.stack_id], name.value].append(r.id)
                if store is ssm:
                    parameter_names[r.stack_id][r.logical_id] = name.value
    seen = set()

    def record(r, target, op, ref=None, config=False):
        key = (r.id, target, op, config) if config else (r.id, target, op)
        if (
            key in seen
            or target not in graph.resources
            or graph.resources[target].condition_state == "false"
        ):
            return
        seen.add(key)
        result["edges"].append(
            {
                "id": "startup-" + hashlib.sha256(repr(key).encode()).hexdigest()[:20],
                "kind": "CONFIG_REFERENCE" if config else "BOOTSTRAP",
                "operation": op,
                "source_id": r.id,
                "target_id": target,
                "status": "conditional",
                "rule_id": "cfn.dynamic_reference" if config else "cfn.userdata",
                "origin": "automatic",
                "reference": ref,
                "evidence_ids": [],
            }
        )

    occurrences: dict[tuple[str, str], dict] = {}

    def named(r, service, name, *, config):
        store = secrets if service == "SecretsManager" else ssm
        choices = store.get((boundaries[r.stack_id], name), [])
        if len(choices) == 1 and choices[0] != r.id:
            record(r, choices[0], service, config=config)
            return
        context = "DYNAMIC" if config else "STARTUP"
        reason = "AMBIGUOUS" if len(choices) > 1 else "UNRESOLVED"
        code = f"CFN_{context}_{reason}"
        key = (r.id, code)
        if key not in occurrences:
            row = {"severity": "warning", "code": code, "scope": r.id}
            occurrences[key] = row
            result["diagnostics"].append(row)
        else:
            row = occurrences[key]
            row["count"] = row.get("count", 1) + 1

    renderers = {
        key: HintText(stack, loader.conditions[key], {**loader.pseudo[key], **parameter_names[key]})
        for key, stack in graph.stacks.items()
        if key in loader.conditions
    }
    for r in graph.resources.values():
        if r.condition_state == "false":
            continue
        strings = renderers[r.stack_id].strings
        for value in strings(r.properties):
            for service, name in dynamic_names(value):
                named(r, service, name, config=True)
        if r.type not in {
            "AWS::EC2::Instance",
            "AWS::EC2::LaunchTemplate",
            "AWS::AutoScaling::LaunchConfiguration",
        }:
            continue
        props = fields(r.properties)
        if r.type == "AWS::EC2::LaunchTemplate":
            props = fields(props.get("LaunchTemplateData"))
        script = props.get("UserData")
        if not script:
            continue
        text = "\n".join(
            line
            for s in strings(script)
            for line in s.splitlines()
            if not line.lstrip().startswith("#")
        )
        startup_hints(result["nodes"][r.id], text, script.source.line)
        ops = set()
        if re.search(r"\bmount\s+.*(?:nfs|efs)", text):
            ops.add("EFS")
        if re.search(r"\baws\s+s3(?:api)?\s+|s3://", text):
            ops.add("S3")
        if re.search(r"\b(?:mysql|psql|DB_HOST|DATABASE_URL)\b", text, re.IGNORECASE):
            ops.add("RDS")
        region = loader.pseudo[r.stack_id]["AWS::Region"]
        for service, name in startup_reads(text, region):
            ops.add(service)
            named(r, service, name, config=False)
        for ref in refs[r.id]:
            dest = ref.resolved_target_ids[0]
            if dest not in graph.resources:
                continue
            service = graph.resources[dest].type.partition("::")[2].partition("::")[0]
            if service in {"EFS", "RDS", "S3"} and service in ops:
                record(r, dest, service, ref.id)
        if re.search(r"\bcfn-init\b", text):
            ops.add("cfn-init")
            doc = loader.docs.get(base / r.source.template)
            if doc:
                resources = fields(fields(doc.root).get("Resources"))
                meta = fields(fields(resources.get(r.logical_id)).get("Metadata"))
                init = meta.get("AWS::CloudFormation::Init")
                for part, line in init_commands(init, text, r.logical_id, strings):
                    startup_hints(result["nodes"][r.id], part, line)
                    for service, name in startup_reads(part, region):
                        ops.add(service)
                        named(r, service, name, config=False)
        if ops:
            result["nodes"][r.id]["bootstrap"] = {
                "operations": sorted(ops),
                "line": script.source.line,
            }
