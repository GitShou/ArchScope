"""Static traffic policy facts. Keep opaque inputs out of the report."""

import hashlib
import ipaddress
import re
from collections import Counter, defaultdict
from typing import Any

from .properties import Target, properties

SG = "AWS::EC2::SecurityGroup"
ACL = "AWS::EC2::NetworkAcl"
SUBNET = "AWS::EC2::Subnet"
ENTRY = ACL + "Entry"
BIND = "AWS::EC2::SubnetNetworkAclAssociation"
INGRESS = SG + "Ingress"
EGRESS = SG + "Egress"
VPC = "AWS::EC2::VPC"
ID_ATTRIBUTES = {SG: "GroupId", ACL: "NetworkAclId", SUBNET: "SubnetId", VPC: "VpcId"}

POLICY_TYPES = {
    "aws_security_group_rule": "AWS::EC2::SecurityGroupRule",
    "aws_vpc_security_group_ingress_rule": INGRESS,
    "aws_vpc_security_group_egress_rule": EGRESS,
    "aws_network_acl": ACL,
    "aws_network_acl_rule": ENTRY,
    "aws_network_acl_association": BIND,
}


def _number(v, limit=65535):
    if isinstance(v, (int, str)) and re.fullmatch("[0-9]{1,5}", str(v)) and int(v) <= limit:
        return int(v)
    return None


def _cidr(v):
    if not isinstance(v, str) or len(v) > 64 or "%" in v or "/" not in v:
        return None
    try:
        return str(ipaddress.ip_network(v, strict=False))
    except ValueError:
        return None


def _many(v):
    return v if isinstance(v, list) else [v]


def _directions(raw):
    if raw in (True, "true", "egress"):
        return "out"
    if raw in (False, "false", "ingress"):
        return "in"
    return None


def _transport(row):
    protocol = str(row.get("ipprotocol", row.get("protocol", ""))).upper()
    protocol = {"-1": "ALL", "6": "TCP", "17": "UDP", "1": "ICMP", "58": "ICMPV6"}.get(
        protocol, protocol
    )
    if protocol not in ("ALL", "TCP", "UDP", "ICMP", "ICMPV6"):
        protocol = "UNKNOWN"
    ports = row.get("portrange")
    if isinstance(ports, list):
        ports = ports[0] if ports else None
    ports = ports if isinstance(ports, dict) else {}
    start = _number(row.get("fromport", ports.get("from")))
    end = _number(row.get("toport", ports.get("to")))
    if start is None or end is None or start > end or protocol not in ("TCP", "UDP"):
        start = end = None
    return protocol, start, end


def _peers(row, owner, resolve):
    if row.get("self") is True:
        yield "peer", owner
    for name in (
        "securitygroups",
        "referencedsecuritygroupid",
        "sourcesecuritygroupid",
        "destinationsecuritygroupid",
    ):
        for ref in _many(row.get(name, [])):
            yield "peer", resolve(ref, SG)
    for name in (
        "cidrip",
        "cidrblock",
        "cidrblocks",
        "cidripv4",
        "cidripv6",
        "ipv6cidrblock",
        "ipv6cidrblocks",
    ):
        for addr in _many(row.get(name, [])):
            yield "cidr", _cidr(addr)
    if any("prefixlist" in name for name in row):
        yield "cidr", None


def policies(graph: Any, result: dict) -> None:
    nodes = result["nodes"]
    kinds = {
        k: n["type"]
        for k, n in nodes.items()
        if n.get("state") != "false" and n.get("tf_instances") != []
    }
    interest = {SG, ACL, SUBNET, BIND, ENTRY, INGRESS, EGRESS, SG + "Rule"}
    if not any(t in interest for t in kinds.values()) and not result.get("network", {}).get(
        "routes"
    ):
        result.pop("network", None)
        return
    attrs = {i: properties(graph.resources[i]) for i, t in kinds.items() if t in interest}
    groups: dict[str, dict[str, Any]] = {}
    acls: dict[str, dict[str, Any]] = {}
    subnets: dict[str, dict[str, str]] = {}
    bindings: dict[str, set[str | None]] = defaultdict(set)
    rules: list[dict[str, Any]] = []
    unbound = set()
    limits = set()

    def resolve(ref, kind):
        if (
            isinstance(ref, Target)
            and kinds.get(ref.id) == kind
            and nodes[ref.id].get("state") == "true"
            and ref.attribute in (None, "id", "Id", "terraform:id", ID_ATTRIBUTES[kind])
        ):
            return ref.id
        return None

    for ident, p in attrs.items():
        t = kinds[ident]
        row: dict[str, Any] = {}
        if vpc := resolve(p.get("vpcid"), VPC):
            row["vpc"] = vpc
        if t == SUBNET:
            if cidr := _cidr(p.get("cidrblock")):
                row["cidr"] = cidr
            subnets[ident] = row
        elif t in (SG, ACL):
            if (
                nodes[ident].get("state") != "true"
                or nodes[ident].get("tf_instances") is not None
                or "dynamic" in p
            ):
                row["partial"] = True
            if t == SG:
                groups[ident] = row
                if not graph.resources[ident].input_type and "securitygroupegress" not in p:
                    row["defaultEgress"] = True
            else:
                acls[ident] = row
                for s in _many(p.get("subnetids", [])):
                    if subnet := resolve(s, SUBNET):
                        bindings[subnet].add(ident)
        elif t == BIND and (subnet := resolve(p.get("subnetid"), SUBNET)):
            bindings[subnet].add(
                resolve(p.get("networkaclid"), ACL) if nodes[ident].get("state") == "true" else None
            )
    for subnet, ids in bindings.items():
        if len(ids) != 1:
            continue
        acl = next(iter(ids))
        if acl is None:
            continue
        owner = acls[acl].get("vpc")
        if owner and subnets[subnet].get("vpc") not in (None, owner):
            continue
        subnets[subnet]["acl"] = acl

    def add(source, owner, direction, row, acl):
        store = acls if acl else groups
        if owner not in store:
            unbound.add("acl" if acl else "sg")
            return
        if not direction or not isinstance(row, dict) or nodes[source].get("state") != "true":
            store[owner]["partial"] = True
            return
        if not acl and direction == "out":
            store[owner].pop("defaultEgress", None)
        protocol, start, end = _transport(row)
        number = _number(row.get("rulenumber", row.get("ruleno")), 32766) if acl else None
        action = str(row.get("ruleaction", row.get("action", ""))).lower() if acl else "allow"
        choices = list(_peers(row, owner, resolve)) or [("cidr", None)]
        for field, value in choices:
            if len(rules) >= 8192:
                store[owner]["partial"] = True
                limits.add(owner)
                return
            if field == "peer" and (acl or value not in groups):
                value = None
            if (
                (acl and not number)
                or action not in ("allow", "deny")
                or protocol == "UNKNOWN"
                or (protocol in ("TCP", "UDP") and start is None)
                or value is None
            ):
                decision = "unknown"
                store[owner]["partial"] = True
            else:
                decision = action
            fact = {
                "source": source,
                "owner": owner,
                "direction": direction,
                "kind": "acl" if acl else "sg",
                "protocol": protocol,
                "action": decision,
                "number": number,
                "start": start,
                "end": end,
                field: value,
            }
            rules.append({k: v for k, v in fact.items() if v is not None})

    for source, p in attrs.items():
        t = kinds[source]
        if t in (ACL, SG):
            for direction, key in (("in", "ingress"), ("out", "egress")):
                for item in _many(p.get("securitygroup" + key, p.get(key, []))):
                    add(source, source, direction, item, t == ACL)
        elif t == ENTRY:
            add(
                source,
                resolve(p.get("networkaclid"), ACL),
                _directions(p.get("egress", False)),
                p,
                True,
            )
        elif t in (INGRESS, EGRESS, SG + "Rule"):
            owner = resolve(p.get("groupid", p.get("securitygroupid")), SG)
            add(
                source,
                owner,
                {INGRESS: "in", EGRESS: "out"}.get(t, _directions(p.get("type"))),
                p,
                False,
            )

    counts = Counter(
        (r["owner"], r["direction"], r.get("number")) for r in rules if r["kind"] == "acl"
    )
    seen = set()
    for r in rules:
        if counts[r["owner"], r["direction"], r.get("number")] > 1:
            acls[r["owner"]]["partial"] = True
            r["action"] = "unknown"
        if r.get("peer") and r["owner"] != r["peer"] and r["action"] == "allow":
            a, b = r["owner"], r["peer"]
            if r["direction"] == "in":
                a, b = b, a
            rule_key = (a, b, r["protocol"], r.get("start"), r.get("end"))
            if rule_key in seen:
                continue
            seen.add(rule_key)
            result["edges"].append(
                {
                    "id": "sg-" + hashlib.sha256(repr(rule_key).encode()).hexdigest()[:24],
                    "source_id": a,
                    "target_id": b,
                    "kind": "SG_RULE",
                    "operation": r["protocol"],
                    "status": "conditional",
                    "origin": "automatic",
                    "rule_id": "network.sg",
                    "evidence_ids": [],
                }
            )
    for category in sorted(unbound):
        for entry in (acls if category == "acl" else groups).values():
            entry["partial"] = True
        result["diagnostics"].append(
            {"severity": "info", "code": "NETWORK_RULE_OWNER_UNRESOLVED", "scope": category}
        )
    if limits:
        result["diagnostics"].append(
            {"severity": "warning", "code": "NETWORK_RULE_LIMIT", "scope": "network"}
        )
        result["metadata"]["partial"] = True
    result.setdefault("network", {}).update(groups=groups, acls=acls, subnets=subnets, rules=rules)
