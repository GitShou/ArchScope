"""Bridge to the pinned IaC resolver. No raw property values leave this module."""

import json
import re

from template_diagram_generator.loader import TemplateError
from template_diagram_generator.models import RootInput, TerraformInput
from template_diagram_generator.publication import architecture_json, public_model
from template_diagram_generator.resolver import ResolveError
from template_diagram_generator.semantics import analyze
from template_diagram_generator.terraform import resolve_terraform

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
        graphs.append(resolve_terraform(tf, base))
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

    result["code_operations"] = list(operations(base, graph))
    if preview:
        from .assist import candidates

        result["candidates"] = list(candidates(base, graph, result["code_operations"]))
    return result


def operations(base, graph):
    for r in graph.resources.values():
        if r.type != "AWS::Lambda::Function" or r.condition_state != "true":
            continue
        props = r.evaluated_properties
        handler = props.property("Handler") or props.property("handler")
        if not handler:
            continue
        for key, op, source in calls(base, handler.value):
            for ref in graph.references.values():
                if (
                    ref.source_entity != r.id
                    or ref.status != "resolved"
                    or len(ref.resolved_target_ids) != 1
                ):
                    continue
                if ref.path[-3:] != ("Environment", "Variables", key) and ref.path[-4:] != (
                    "environment",
                    0,
                    "variables",
                    key,
                ):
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
            if isinstance(identity, str) and identity:
                node["physical_name"] = identity
        for field in (
            *CATALOG.get(kind, {}).get("fields", []),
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
            value = literal(cfn, alias)
            if value is not None:
                node.setdefault("expected", {})[field] = value
