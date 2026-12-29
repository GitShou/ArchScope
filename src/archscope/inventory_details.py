"""Read only additional configured service relationships under the shared API allowance."""

from itertools import batched

from botocore.exceptions import BotoCoreError, ClientError

from .catalog import CATALOG
from .inventory_relations import link, networking, project_relations, publish
from .mapping import normalize_inventory

ERRORS = (BotoCoreError, ClientError, TimeoutError)
INCOMPLETE = (*ERRORS, KeyError, TypeError, ValueError, AttributeError)
WAF_SCOPES = ("REGIONAL", "CLOUDFRONT")
# ResourceType is not optional for a complete scan: omission returns ALBs only.
WAF_RESOURCES = (
    "APPLICATION_LOAD_BALANCER",
    "API_GATEWAY",
    "APPSYNC",
    "COGNITO_USER_POOL",
    "APP_RUNNER_SERVICE",
    "VERIFIED_ACCESS_INSTANCE",
    "AMPLIFY",
    "AMPLIFY_GEN_3",
    "ELB_PROXY",
    "AGENTCORE_GATEWAY",
)
WAF_ASSOCIATION = "AWS::WAFv2::WebACLAssociation"
WAF_ACL = "AWS::WAFv2::WebACL"


def failure_reason(error: Exception) -> str:
    """Preserve the cause without retaining SDK messages or the response body."""
    reason = "invalid_response"
    if isinstance(error, ClientError):
        code = error.response.get("Error", {}).get("Code")
        if code in {
            "AccessDenied",
            "AccessDeniedException",
            "UnauthorizedOperation",
            "UnauthorizedException",
            "ForbiddenException",
            "AuthorizationError",
            "AuthorizationErrorException",
            "AuthFailure",
            "WAFUnauthorizedOperationException",
        }:
            reason = "permission_denied"
        elif code in {
            "Throttling",
            "ThrottlingException",
            "RequestLimitExceeded",
            "SlowDown",
            "TooManyRequestsException",
            "LimitExceededException",
            "TooManyRequests",
        }:
            reason = "throttled"
        else:
            reason = "api_error"
    elif isinstance(error, TimeoutError) and error.args == ("limit",):
        reason = "api_limit"
    elif isinstance(error, (*ERRORS, OSError)):
        reason = "connection"
    return reason


def failure(result, kind, method, error):
    reason = failure_reason(error)
    row = {"type": kind, "api": method, "reason": reason}
    if row not in result["failures"]:
        result["failures"].append(row)


def waf_associations(result, call, project):
    complete = result["coverage"].get(WAF_ACL) == "complete"
    arns = {
        it["arn"]
        for it in result["items"]
        if it["type"] == WAF_ACL and it["properties"]["Scope"] == "REGIONAL"
    }
    method = "list_resources_for_web_acl"
    for acl in sorted(arns):
        for resource_type in WAF_RESOURCES:
            try:
                targets = call("wafv2", method, WebACLArn=acl, ResourceType=resource_type)[
                    "ResourceArns"
                ]
                if not isinstance(targets, list):
                    raise TypeError()
                for target in targets:
                    item = project(WAF_ASSOCIATION, target, ".", (), method, acl)
                    item["properties"]["WebACLArn"] = acl
                    result["items"].append(item)
            except INCOMPLETE as exc:
                if isinstance(exc, TimeoutError):
                    raise
                failure(result, WAF_ASSOCIATION, method, exc)
                complete = False
    return "complete" if complete else "partial"


def _waf_rules(item, rules):
    pending = [r.get("Statement", {}) for r in rules]
    while pending:
        part = pending.pop()
        for key, target, relation in (
            ("IPSetReferenceStatement", "WAFv2::IPSet", "ip_set"),
            ("RuleGroupReferenceStatement", "WAFv2::RuleGroup", "rule_group"),
        ):
            link(item, relation, target, part.get(key, {}).get("ARN"))
        for key in ("AndStatement", "OrStatement"):
            pending.extend(part.get(key, {}).get("Statements", []))
        for key, nested in (
            ("NotStatement", "Statement"),
            ("RateBasedStatement", "ScopeDownStatement"),
            ("ManagedRuleGroupStatement", "ScopeDownStatement"),
        ):
            if key in part and nested in part[key]:
                pending.append(part[key][nested])


def _description(item, call, method):
    kind = item["type"]
    identity = item["id"]
    props = item["properties"]
    if kind == "AWS::StepFunctions::StateMachine":
        row = call("stepfunctions", method, stateMachineArn=identity, includedData="METADATA_ONLY")
        id_key = "stateMachineArn"
    elif kind.startswith("AWS::WAFv2::"):
        component = kind.split("::")[-1]
        row = call("wafv2", method, Scope=props["Scope"], Name=props["Name"], Id=identity)[
            component
        ]
        id_key = "Id"
        item["_detail_arn"] = row.get("ARN")
        if row.get("ARN") != item.get("arn"):
            raise ValueError("changed WAF object")
    else:
        group, name = identity.split("/", 1)
        row = call("scheduler", method, GroupName=group, Name=name)
        id_key = "Arn"
    if id_key != "Id":
        item["_detail_arn"] = row.get(id_key)
    if row[id_key] != (item["arn"] if id_key == "Arn" else identity):
        raise ValueError("wrong detail")
    for key in CATALOG[kind]["fields"]:
        if key in props and key in row and row[key] != props[key]:
            raise ValueError("changed between calls")
    _project_detail(item, row)


def _project_detail(item, row):
    kind = item["type"]
    for k in CATALOG[kind]["extra"]:
        if k != "Scope" and isinstance(row.get(k), (str, int)):
            item["properties"][k] = row[k]
    if kind.startswith("AWS::WAFv2::"):
        _waf_rules(item, row.get("Rules", []))
    elif kind == "AWS::StepFunctions::StateMachine":
        link(item, "role", "IAM::Role", row.get("roleArn"))
    elif kind == "AWS::Scheduler::Schedule":
        project_relations(item, row)
    elif kind == "AWS::OpenSearchService::Domain":
        networking(item, row.get("VPCOptions", {}))


def _batch(entries, call, method):
    ids = [item["id"] for item in entries]
    domain = method == "describe_domains"
    if domain:
        rows = call("opensearch", method, DomainNames=ids)["DomainStatusList"]
        field = "DomainName"
    else:
        rows = call("opensearchserverless", method, ids=ids)["collectionDetails"]
        field = "id"
    results = {}
    for row in rows:
        key = row[field]
        if key in ids and results.setdefault(key, row) != row:
            results[key] = None
    failed = False
    for item in entries:
        row = results.get(item["id"])
        if row and not domain:
            item["_detail_arn"] = row.get("arn")
        if not row or (
            not domain
            and (
                row.get("arn") != item.get("arn")
                or row.get("name") != item["properties"].get("name")
            )
        ):
            failed = True
            continue
        if domain and isinstance(row.get("ARN"), str) and row["ARN"].startswith("arn:"):
            item["arn"] = row["ARN"]
        _project_detail(item, row)
    if failed:
        raise ValueError("missing description")


def _dns(item, call):
    cursor = {}
    seen = set()
    while True:
        page = call("route53", "list_resource_record_sets", HostedZoneId=item["id"], **cursor)
        for record in page["ResourceRecordSets"]:
            # TXT and other record values, including validation secrets, are never retained.
            if record.get("Type") in {"A", "AAAA"}:
                link(item, "dns_alias", "DNS", record.get("AliasTarget", {}).get("DNSName"))
        if not page["IsTruncated"]:
            return
        cursor = {
            "StartRecordName": page["NextRecordName"],
            "StartRecordType": page["NextRecordType"],
        }
        if "NextRecordIdentifier" in page:
            cursor["StartRecordIdentifier"] = page["NextRecordIdentifier"]
        pos = tuple(cursor.values())
        if pos in seen:
            raise ValueError("pagination loop")
        seen.add(pos)


def _load_balancer(item, call, pages):
    args = {"LoadBalancerArn": item["id"]}
    for page in pages(call, "elbv2", "describe_listeners", args):
        for listener in page["Listeners"]:
            arn = listener["ListenerArn"]
            link(item, "listener", "ElasticLoadBalancingV2::Listener", arn)
            _forward(item, listener.get("DefaultActions", []))
            if item["properties"].get("Type") != "application":
                continue
            for listing in pages(call, "elbv2", "describe_rules", {"ListenerArn": arn}):
                for rule in listing["Rules"]:
                    link(item, "rule", "ElasticLoadBalancingV2::ListenerRule", rule.get("RuleArn"))
                    _forward(item, rule.get("Actions", []))


def _forward(item, actions):
    for action in actions:
        if action.get("Type") == "forward":
            for target in [action, *action.get("ForwardConfig", {}).get("TargetGroups", [])]:
                link(
                    item,
                    "forward",
                    "ElasticLoadBalancingV2::TargetGroup",
                    target.get("TargetGroupArn"),
                )


def _other(item, call, pages):
    identity = item["id"]
    kind = item["type"]
    if kind == "AWS::ElasticLoadBalancingV2::LoadBalancer":
        _load_balancer(item, call, pages)
    elif kind == "AWS::RDS::DBProxy":
        for page in pages(call, "rds", "describe_db_proxy_targets", {"DBProxyName": identity}):
            for target in page["Targets"]:
                link(item, "proxy_target", "ARN", target.get("TargetArn"))
    elif kind == "AWS::IAM::Role":
        for page in pages(call, "iam", "list_attached_role_policies", {"RoleName": identity}):
            for policy in page["AttachedPolicies"]:
                link(item, "policy", "IAM::Policy", policy.get("PolicyArn"))
    elif kind == "AWS::Route53::HostedZone":
        _dns(item, call)
    elif kind == "AWS::Cognito::UserPool":
        for page in pages(
            call,
            "cognito-idp",
            "list_identity_providers",
            {"UserPoolId": identity, "MaxResults": 60},
        ):
            for provider in page["Providers"]:
                link(
                    item,
                    "identity_provider",
                    "Cognito::UserPoolIdentityProvider",
                    provider.get("ProviderName"),
                )
    elif kind == "AWS::EKS::Cluster":
        row = call("eks", "describe_cluster", name=identity)["cluster"]
        item["_detail_arn"] = row.get("arn")
        if row["name"] != identity:
            raise ValueError("wrong cluster")
        link(item, "role", "IAM::Role", row.get("roleArn"))
        networking(item, row.get("resourcesVpcConfig", {}))
    elif kind == "AWS::Lambda::Function":
        for page in pages(call, "lambda", "list_event_source_mappings", {"FunctionName": identity}):
            for mapping in page["EventSourceMappings"]:
                link(item, "event_source", "ARN", mapping.get("EventSourceArn"))


def enrich(result, call, pages):
    """List all types before requesting details, so one large type cannot starve its peers."""
    grouped = {}
    for item in result["items"]:
        grouped.setdefault(item["type"], []).append(item)
    for kind, items in grouped.items():
        method = CATALOG[kind].get("describe")
        if not method:
            continue
        batch = {"describe_domains": 5, "batch_get_collection": 100}.get(method, 1)
        for entries in batched(items, batch):
            try:
                if batch == 1:
                    _description(entries[0], call, method)
                else:
                    _batch(entries, call, method)
            except INCOMPLETE as error:
                result["coverage"][kind] = "partial"
                failure(result, kind, method, error)
                if isinstance(error, TimeoutError):
                    break
    for item in result["items"]:
        kind = item["type"]
        method = ""

        def track(service, operation, **params):
            nonlocal method
            method = operation
            return call(service, operation, **params)

        try:
            _other(item, track, pages)
        except INCOMPLETE as error:
            result["coverage"]["relations:" + kind] = "partial"
            failure(result, kind, method, error)
    # Some identities (notably OpenSearch domain ARNs) only appear in details.
    # Filter again before publishing any relationships from those descriptions.
    normalize_inventory(result)
    # A foreign parent may be identifiable only at the Describe stage. Do not
    # retain a child that was listed under the now-rejected parent.
    for parent, child, field in (
        ("AWS::EKS::Cluster", "AWS::EKS::Nodegroup", "id"),
        (WAF_ACL, WAF_ASSOCIATION, "arn"),
    ):
        if result["coverage"].get(parent) != "scope_mismatch" or child not in result["coverage"]:
            continue
        valid = {it.get(field) for it in result["items"] if it["type"] == parent}
        result["items"] = [
            it for it in result["items"] if it["type"] != child or it.get("parent") in valid
        ]
        result["coverage"][child] = "scope_mismatch"
    publish(result)
