"""AWS inventory and IaC contracts. JSON syntax is a subset of YAML."""

import json
from pathlib import Path

from .policies import POLICY_TYPES
from .routing import ROUTE_TYPES
from .services_static import STATIC_TYPES

CATALOG = json.loads(Path(__file__).with_name("services.yaml").read_text(encoding="utf-8"))
TYPES = {v["terraform"]: k for k, v in CATALOG.items()}
TYPES.update(STATIC_TYPES)
TYPES.update(ROUTE_TYPES)
TYPES.update(POLICY_TYPES)
TYPES.update(
    aws_route="AWS::EC2::Route",
    aws_route_table_association="AWS::EC2::SubnetRouteTableAssociation",
    aws_rds_cluster_instance="AWS::RDS::DBInstance",
    aws_iam_role_policy="AWS::IAM::RolePolicy",
)
SOURCES = {
    k: (v["service"], v["api"], v["rows"], v["id"], tuple(v["fields"])) for k, v in CATALOG.items()
}


def pagination(service, method):
    if method in {"list_domain_names", "list_resources_for_web_acl"}:
        return None, None
    if service == "wafv2":
        return "NextMarker", "NextMarker"
    if service in {"rds", "docdb", "iam"} or (
        service == "elasticache" and method != "describe_serverless_caches"
    ):
        return "Marker", "Marker"
    if service in {"elbv2", "lambda", "route53", "efs", "cloudfront"}:
        return "Marker", "NextMarker"
    if service in {"logs", "ecs", "ecr", "eks", "stepfunctions", "opensearchserverless"}:
        return "nextToken", "nextToken"
    return {
        "apigateway": ("position", "position"),
        "s3": ("ContinuationToken", "ContinuationToken"),
        "dynamodb": ("ExclusiveStartTableName", "LastEvaluatedTableName"),
    }.get(service, ("NextToken", "NextToken"))
