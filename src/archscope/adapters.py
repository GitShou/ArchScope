"""Bridge to the pinned IaC resolver. No raw property values leave this module."""

import json
import re

from template_diagram_generator.loader import TemplateError
from template_diagram_generator.models import RootInput, TerraformInput
from template_diagram_generator.publication import architecture_json, public_model
from template_diagram_generator.resolver import ResolveError
from template_diagram_generator.semantics import analyze

from .catalog import CATALOG, TYPES
from .python_ops import calls

ANALYSIS_ERRORS = (TemplateError, ResolveError)


def parse(base, roots, *, preview=False, cfn_inputs=None):
    cf = [RootInput(key, path) for key, kind, path in roots if kind == "cfn"]
    tf = tuple(TerraformInput(key, path) for key, kind, path in roots if kind == "terraform")
    graphs = []
    if cf:
        from .cfn import evaluate

        model, schema, mapped, loader = evaluate(base, cf, cfn_inputs or {})
        graphs.append(model)
    if tf:
        from .iac_resolvers import TerraformResolver

        graphs.append(TerraformResolver(base.resolve()).run(tf))
    graph = graphs[0]
    for extra in graphs[1:]:
        for name in ("resources", "references", "stacks"):
            if getattr(graph, name).keys() & getattr(extra, name).keys():
                raise ValueError("duplicate graph ID")
        from dataclasses import replace

        graph = replace(
            graph,
            resources=graph.resources | extra.resources,
            references=graph.references | extra.references,
            stacks=graph.stacks | extra.stacks,
            diagnostics=graph.diagnostics + extra.diagnostics,
        )
    result = json.loads(architecture_json(public_model(analyze(graph))))
    enrich_nodes(graph, result)
    from .integration import infrastructure_hints

    infrastructure_hints(graph, result)
    if cf:
        from .cfn import bootstrap

        bootstrap(base, model, loader, result)
        result["cfn"] = schema
        result["nested_templates"] = mapped
        if any(s.status == "unresolved" for s in model.stacks.values()):
            result["metadata"]["partial"] = True
    if tf:
        from .tf_dependencies import supplement

        supplement(base, graph, result)
        # A missing local module can be created or repaired outside the cache
        # walk. Remote modules are intentionally left unresolved by this tool.
        if any(
            d["code"] in {"TERRAFORM_MODULE_UNAVAILABLE", "TERRAFORM_MODULE_PATH"}
            for d in result["diagnostics"]
        ):
            result["metadata"]["partial"] = True

    from .services_static import enrich_services

    enrich_services(graph, result)
    from .routing import routes

    routes(graph, result)
    from .policies import policies

    policies(graph, result)
    index = environment_references(graph)
    result["code_operations"] = list(operations(base, graph, index))
    if preview:
        from .assist import candidates
        from .investigation_sources import source_bindings

        result["_source_bindings"] = source_bindings(graph, index)
        result["candidates"] = list(candidates(base, graph, result["code_operations"], index))
    return result


def environment_references(graph) -> dict[str, list]:
    """Index shared Lambda bindings, leaving confirmation and suggestions independent."""
    index: dict[str, list] = {
        r.id: []
        for r in graph.resources.values()
        if r.type == "AWS::Lambda::Function" and r.condition_state == "true"
    }
    if not index:
        return index
    for ref in graph.references.values():
        if (
            ref.source_entity in index
            and ref.status == "resolved"
            and len(ref.resolved_target_ids) == 1
            and (
                ref.path[-3:-1] == ("Environment", "Variables")
                or ref.path[-4:-1] == ("environment", 0, "variables")
            )
        ):
            index[ref.source_entity].append(ref)
    return index


def operations(base, graph, index=None):
    if index is None:
        index = environment_references(graph)
    for source_id, refs in index.items():
        if not refs:
            continue
        r = graph.resources[source_id]
        props = r.evaluated_properties
        handler = props.property("Handler") or props.property("handler")
        if not handler:
            continue
        for key, op, source in calls(base, handler.value):
            for ref in refs:
                if ref.path[-1] != key:
                    continue
                dest = graph.resources.get(ref.resolved_target_ids[0])
                if (
                    dest
                    and dest.type == op[3]
                    and dest.condition_state == "true"
                    and ref.kind in ("REF", "TERRAFORM_REFERENCE")
                    and ref.attribute is None
                ):
                    yield {
                        "from": r.id,
                        "to": dest.id,
                        "operation": op[1],
                        "kind": op[4],
                        "reference": ref.id,
                        "source": source,
                    }


NAMES = {
    "Lambda::Function": ("FunctionName", "function_name"),
    "S3::Bucket": ("BucketName", "bucket"),
    "SQS::Queue": ("QueueName", "name"),
    "DynamoDB::Table": ("TableName", "name"),
    "RDS::DBInstance": ("DBInstanceIdentifier", "identifier"),
    "RDS::DBCluster": ("DBClusterIdentifier", "cluster_identifier"),
    "DocDB::DBCluster": ("DBClusterIdentifier", "cluster_identifier"),
    "DocDB::DBInstance": ("DBInstanceIdentifier", "identifier"),
    "ElastiCache::ReplicationGroup": ("ReplicationGroupId", "replication_group_id"),
    "ElastiCache::ServerlessCache": ("ServerlessCacheName", "name"),
    "ElastiCache::CacheCluster": ("ClusterName", "cluster_id"),
    "IAM::Role": ("RoleName", "name"),
    "Logs::LogGroup": ("LogGroupName", "name"),
    "CloudWatch::Alarm": ("AlarmName", "alarm_name"),
    "EKS::Cluster": ("Name", "name"),
    "ECR::Repository": ("RepositoryName", "name"),
    "StepFunctions::StateMachine": ("StateMachineName", "name"),
    "OpenSearchService::Domain": ("DomainName", "domain_name"),
    "OpenSearchServerless::Collection": ("Name", "name"),
    "SSM::Parameter": ("Name", "name"),
    "SSM::Document": ("Name", "name"),
    "SSM::Association": ("AssociationName", "association_name"),
    "WAFv2::WebACL": ("Name", "name"),
    "WAFv2::RuleGroup": ("Name", "name"),
    "WAFv2::IPSet": ("Name", "name"),
    "WAFv2::WebACLAssociation": ("ResourceArn", "resource_arn"),
    "Scheduler::Schedule": ("Name", "name"),
    "Scheduler::ScheduleGroup": ("Name", "name"),
}


def enrich_nodes(graph, result):
    for key, r in graph.resources.items():
        node = result["nodes"][key]
        kind = node["type"] = TYPES.get(r.type, r.type)

        def literal(*names, resource=r):
            for name in names:
                prop = resource.evaluated_properties.property(name)
                if (
                    prop
                    and prop.kind == "literal"
                    and isinstance(prop.value, (str, int, float, bool))
                ):
                    return prop.value
                if (
                    resource.input_type
                    and prop is None
                    and isinstance(resource.properties.value, dict)
                ):
                    raw = resource.properties.value.get(name)
                    if (
                        raw
                        and isinstance(raw.value, (str, int, float, bool))
                        and not any(t in str(raw.value) for t in ("${", "%{"))
                    ):
                        return raw.value
            return None

        if (
            kind
            in {
                "AWS::ApiGateway::DomainName",
                "AWS::ApiGatewayV2::DomainName",
                "AWS::Route53::RecordSet",
                "aws_api_gateway_domain_name",
                "aws_apigatewayv2_domain_name",
                "aws_route53_record",
            }
            and node.get("state") == "true"
        ):
            import hashlib

            record = kind in {"AWS::Route53::RecordSet", "aws_route53_record"}
            host = literal("Name", "name") if record else literal("DomainName", "domain_name")
            if (
                isinstance(host, str)
                and re.fullmatch(r"(?i)[a-z0-9-]+(?:[.][a-z0-9-]+)+[.]?", host)
                and (not record or literal("Type", "type") in {"A", "AAAA", "CNAME"})
            ):
                node["dns_key"] = hashlib.sha256(host.lower().rstrip(".").encode()).hexdigest()
        names = NAMES.get(kind[5:])
        if names:
            identity = literal(*names)
            if kind == "AWS::Scheduler::Schedule" and isinstance(identity, str):
                group = literal("GroupName", "group_name")
                # An unresolved group reference must not bind a same-name default schedule.
                if group is None and not any(
                    r.evaluated_properties.property(k) for k in ("GroupName", "group_name")
                ):
                    group = "default"
                identity = f"{group}/{identity}" if isinstance(group, str) and group else None
            if isinstance(identity, str) and identity and "{{resolve:" not in identity:
                node["physical_name"] = identity
        for field in (
            *CATALOG.get(kind, {}).get("fields", []),
            *CATALOG.get(kind, {}).get("extra", []),
            "Port",
            "Protocol",
            "DestinationCidrBlock",
            "AvailabilityZone",
        ):
            cfn = field[0].upper() + field[1:]
            alias = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", cfn).lower()
            alias = {
                "DBInstanceClass": "instance_class",
                "DBClusterIdentifier": "cluster_identifier",
                "MultiAZ": "multi_az",
                "RequireTLS": "require_tls",
                "CacheNodeType": "node_type",
                "NumCacheNodes": "num_cache_nodes",
                "MemorySize": "memory_size",
            }.get(field, alias)
            if kind == "AWS::StepFunctions::StateMachine":
                cfn = {"name": "StateMachineName", "type": "StateMachineType"}.get(field, cfn)
            if field == "IPAddressVersion":
                alias = "ip_address_version"
            value = literal(cfn, alias)
            if value is not None and "{{resolve:" not in str(value):
                node.setdefault("expected", {})[field] = value
