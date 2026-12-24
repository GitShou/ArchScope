"""Project service relationships only. These are configuration facts, never observed traffic."""

import re

_PARENTS = {
    "AWS::Cognito::UserPoolClient": "Cognito::UserPool",
    "AWS::ECS::Service": "ECS::Cluster",
    "AWS::EKS::Nodegroup": "EKS::Cluster",
    "AWS::Events::Rule": "Events::EventBus",
    "AWS::WAFv2::WebACLAssociation": "WAFv2::WebACL",
}
_DIMENSIONS = {
    "InstanceId": "EC2::Instance",
    "VolumeId": "EC2::Volume",
    "FunctionName": "Lambda::Function",
    "TableName": "DynamoDB::Table",
    "BucketName": "S3::Bucket",
    "DBInstanceIdentifier": "RDS::DBInstance",
    "DBClusterIdentifier": "RDS::DBCluster",
    "AutoScalingGroupName": "AutoScaling::AutoScalingGroup",
}
_DNS = re.compile(r"[a-zA-Z0-9_-]+(?:[.][a-zA-Z0-9_-]+)+[.]?")


def link(item, relation, target, value):
    if not isinstance(value, str) or not value or len(value) > 2048:
        return
    if target == "ARN" and not value.startswith("arn:"):
        return
    if target == "DNS" and not _DNS.fullmatch(value):
        return
    item.setdefault("_links", set()).add((relation, "AWS::" + target, value))


def project_relations(item, row):
    """Use named fields only. Do not retain raw responses between page reads."""
    kind = item["type"]
    if kind in _PARENTS:
        link(item, "parent", _PARENTS[kind], item.get("parent"))
    link(item, "vpc", "EC2::VPC", row.get("VpcId"))
    link(item, "subnet", "EC2::Subnet", row.get("SubnetId"))
    if kind == "AWS::EC2::Instance":
        link(
            item,
            "instance_profile",
            "IAM::InstanceProfile",
            row.get("IamInstanceProfile", {}).get("Arn"),
        )
        for it in row.get("NetworkInterfaces", []):
            link(item, "network_interface", "EC2::NetworkInterface", it.get("NetworkInterfaceId"))
        for it in row.get("BlockDeviceMappings", []):
            link(item, "attached", "EC2::Volume", it.get("Ebs", {}).get("VolumeId"))
        for it in row.get("SecurityGroups", []):
            link(item, "security_group", "EC2::SecurityGroup", it.get("GroupId"))
    elif kind == "AWS::Lambda::Function":
        link(item, "role", "IAM::Role", row.get("Role"))
        for it in row.get("Layers", []):
            link(item, "layer", "Lambda::LayerVersion", it.get("Arn"))
        networking(item, row.get("VpcConfig", {}))
    elif kind == "AWS::ECS::Service":
        link(item, "task_definition", "ECS::TaskDefinition", row.get("taskDefinition"))
        for it in row.get("loadBalancers", []):
            link(
                item,
                "target_group",
                "ElasticLoadBalancingV2::TargetGroup",
                it.get("targetGroupArn"),
            )
        for it in row.get("serviceRegistries", []):
            link(item, "service_registry", "ServiceDiscovery::Service", it.get("registryArn"))
        networking(item, row.get("networkConfiguration", {}).get("awsvpcConfiguration", {}))
    elif kind in ("AWS::RDS::DBCluster", "AWS::DocDB::DBCluster"):
        for it in row.get("DBClusterMembers", []):
            if type(it.get("IsClusterWriter")) is bool:
                relation = "writer" if it["IsClusterWriter"] else "reader"
                link(
                    item,
                    relation,
                    kind[5:].replace("DBCluster", "DBInstance"),
                    it.get("DBInstanceIdentifier"),
                )
    elif kind == "AWS::RDS::DBInstance":
        for replica in row.get("ReadReplicaDBInstanceIdentifiers", []):
            link(item, "replica", "RDS::DBInstance", replica)
    elif kind == "AWS::ElastiCache::ReplicationGroup":
        for shard in row.get("NodeGroups", []):
            for it in shard.get("NodeGroupMembers", []):
                role = it.get("CurrentRole")
                relation = role if role in ("primary", "replica") else "member"
                link(item, relation, "ElastiCache::CacheCluster", it.get("CacheClusterId"))
            link(item, "shard", "ElastiCache::NodeGroup", shard.get("NodeGroupId"))
    elif kind == "AWS::CloudFront::Distribution":
        link(item, "web_acl", "WAFv2::WebACL", row.get("WebACLId"))
        origins = {r["Id"]: r.get("DomainName") for r in row.get("Origins", {}).get("Items", [])}
        for domain in origins.values():
            link(item, "origin", "DNS", domain)
        for part in [
            row.get("DefaultCacheBehavior", {}),
            *row.get("CacheBehaviors", {}).get("Items", []),
        ]:
            link(item, "behavior", "DNS", origins.get(part.get("TargetOriginId")))
    elif kind in ("AWS::CloudWatch::Alarm", "AWS::CloudWatch::CompositeAlarm"):
        for field in ("AlarmActions", "OKActions", "InsufficientDataActions"):
            for action in row.get(field, []):
                link(item, "notification", "ARN", action)
        for dimension in row.get("Dimensions", []):
            if typ := _DIMENSIONS.get(dimension.get("Name")):
                link(item, "dimension", typ, dimension.get("Value"))
    elif kind == "AWS::SSM::Association":
        link(item, "document", "SSM::Document", row.get("Name"))
        link(item, "managed_instance", "SSM::ManagedInstance", row.get("InstanceId"))
        for it in row.get("Targets", []):
            if it.get("Key") == "InstanceIds":
                for value in it.get("Values", []):
                    if isinstance(value, str) and value.startswith(("i-", "mi-")):
                        link(item, "managed_instance", "SSM::ManagedInstance", value)
    elif kind == "AWS::WAFv2::WebACLAssociation":
        link(item, "protects", "ARN", item["id"])
    elif kind == "AWS::Scheduler::Schedule":
        link(item, "schedule_group", "Scheduler::ScheduleGroup", row.get("GroupName"))
        target = row.get("Target", {})
        status = row.get("State")
        if status in ("ENABLED", "DISABLED"):
            link(
                item,
                "target" if status == "ENABLED" else "disabled_target",
                "ARN",
                target.get("Arn"),
            )
        link(item, "role", "IAM::Role", target.get("RoleArn"))
        link(item, "dead_letter", "SQS::Queue", target.get("DeadLetterConfig", {}).get("Arn"))


def networking(item, vpc):
    for k in ("SubnetIds", "subnetIds", "subnets"):
        for subnet in vpc.get(k, []):
            link(item, "subnet", "EC2::Subnet", subnet)
    for k in ("SecurityGroupIds", "securityGroupIds", "securityGroups"):
        for group in vpc.get(k, []):
            link(item, "security_group", "EC2::SecurityGroup", group)
    link(item, "vpc", "EC2::VPC", vpc.get("VPCId") or vpc.get("VpcId") or vpc.get("vpcId"))


def publish(result):
    out = []
    for item in result["items"]:
        for relation, target, identity in sorted(item.pop("_links", ())):
            out.append(
                {
                    "source_type": item["type"],
                    "source_id": item["id"],
                    "relation": relation,
                    "target_type": target,
                    "target_id": identity,
                }
            )
    result["relations"] = out
