"""Local routing and DNS configuration. These relations never prove traffic."""

import hashlib
import ipaddress
import re
from collections import defaultdict

from .properties import Target, properties

TABLE = "AWS::EC2::RouteTable"
ASSOCIATION = "AWS::EC2::SubnetRouteTableAssociation"
MAIN = "AWS::EC2::MainRouteTableAssociation"
ENDPOINT = "AWS::EC2::VPCEndpoint"
EP_TABLE = "AWS::EC2::VPCEndpointRouteTableAssociation"
EP_SUBNET = "AWS::EC2::VPCEndpointSubnetAssociation"
TRANSIT = "AWS::EC2::TransitGateway"
TRANSIT_TABLE = "AWS::EC2::TransitGatewayRouteTable"
TRANSIT_ROUTE = "AWS::EC2::TransitGatewayRoute"
ATTACHMENT = "AWS::EC2::TransitGatewayAttachment"
PEERING = "AWS::EC2::VPCPeeringConnection"
RECORD = "AWS::Route53::RecordSet"
GROUP = "AWS::Route53::RecordSetGroup"
VPC = "AWS::EC2::VPC"
SUBNET = "AWS::EC2::Subnet"
NAT = "AWS::EC2::NatGateway"
IGW = "AWS::EC2::InternetGateway"
EGRESS = "AWS::EC2::EgressOnlyInternetGateway"
ROUTE = "AWS::EC2::Route"

ROUTE_TYPES = {
    "aws_route": ROUTE,
    "aws_default_route_table": TABLE,
    "aws_main_route_table_association": MAIN,
    "aws_route_table_association": ASSOCIATION,
    "aws_egress_only_internet_gateway": EGRESS,
    "aws_vpc_endpoint_route_table_association": EP_TABLE,
    "aws_vpc_endpoint_subnet_association": EP_SUBNET,
    "aws_ec2_transit_gateway_vpc_attachment": ATTACHMENT,
    "aws_ec2_transit_gateway_route_table": TRANSIT_TABLE,
    "aws_ec2_transit_gateway_route": TRANSIT_ROUTE,
    "aws_vpc_peering_connection": PEERING,
    "aws_route53_record": RECORD,
}


TARGETS = {
    "gatewayid": ("IGW", IGW),
    "natgatewayid": ("NAT", NAT),
    "egressonlygatewayid": ("EIGW", EGRESS),
    "egressonlyinternetgatewayid": ("EIGW", EGRESS),
    "vpcendpointid": ("VPCE", ENDPOINT),
    "transitgatewayid": ("TGW", TRANSIT),
    "vpcpeeringconnectionid": ("PEERING", PEERING),
    "networkinterfaceid": ("ENI", "AWS::EC2::NetworkInterface"),
    "instanceid": ("INSTANCE", "AWS::EC2::Instance"),
}
ATTACHMENTS = (
    ATTACHMENT,
    "AWS::EC2::TransitGatewayVpcAttachment",
    "AWS::EC2::TransitGatewayPeeringAttachment",
)
ANALYZED = {
    TABLE,
    ASSOCIATION,
    MAIN,
    ENDPOINT,
    EP_TABLE,
    EP_SUBNET,
    TRANSIT,
    TRANSIT_TABLE,
    TRANSIT_ROUTE,
    *ATTACHMENTS,
    PEERING,
    RECORD,
    GROUP,
    SUBNET,
    NAT,
    IGW,
    EGRESS,
    ROUTE,
}
MAX_ROUTES = 8192
DNS_ATTRIBUTES = {
    RECORD: {"", "fqdn"},
    "AWS::ApiGateway::DomainName": {"", "regionaldomainname", "distributiondomainname"},
    "AWS::ApiGatewayV2::DomainName": {"", "regionaldomainname"},
    "AWS::CloudFront::Distribution": {"domainname"},
    "AWS::ElasticLoadBalancing::LoadBalancer": {"dnsname"},
    "AWS::ElasticLoadBalancingV2::LoadBalancer": {"dnsname"},
    "AWS::RDS::DBInstance": {"endpoint.address", "address"},
    "AWS::RDS::DBCluster": {
        "endpoint.address",
        "readendpoint.address",
        "endpoint",
        "readerendpoint",
    },
    "AWS::RDS::DBProxy": {"endpoint"},
    "AWS::DocDB::DBCluster": {"endpoint", "readerendpoint"},
    "AWS::S3::Bucket": {"domainname", "regionaldomainname"},
    "AWS::EC2::Instance": {"publicdns", "publicdnsname", "privatedns", "privatednsname"},
}


class _LimitReached(Exception):
    pass


def _items(value):
    return value if isinstance(value, list) else []


def _cidr(props):
    addresses = [
        (k, props[k])
        for k in ("destinationcidrblock", "destinationipv6cidrblock", "cidrblock", "ipv6cidrblock")
        if k in props
    ]
    if len(addresses) != 1 or "destinationprefixlistid" in props:
        return None
    field, raw = addresses[0]
    if not isinstance(raw, str) or not re.fullmatch(r"[\da-fA-F:.]{2,45}/\d{1,3}", raw):
        return None
    try:
        network = ipaddress.ip_network(raw)
    except ValueError:
        return None
    if "ipv6" in field and network.version != 6:
        return None
    return str(network)


class _Routing:
    def __init__(self, graph, result):
        self.result = result
        self.rows = result.setdefault("network", {})["routes"] = []
        self.nodes = {
            i: n
            for i, n in result["nodes"].items()
            if i in graph.resources
            and n["state"] not in ("false", "inactive")
            and n.get("instance_count") != 0
            and n.get("tf_instances") != []
        }
        self.types = {i: n["type"] for i, n in self.nodes.items()}
        self.props = {
            i: properties(graph.resources[i]) for i, t in self.types.items() if t in ANALYZED
        }
        self.seen = set()
        self.bindings = defaultdict(list)
        self.defaults = defaultdict(list)
        self.owners = {}

    def active(self, *ids):
        return all(i in self.nodes and self.nodes[i]["state"] == "true" for i in ids)

    def ref(self, value, *expected):
        if not isinstance(value, Target) or self.types.get(value.id) not in expected:
            return None
        if value.attribute not in (None, "id", "terraform:id"):
            return None
        return value.id

    def record(
        self,
        source,
        target,
        kind,
        *,
        table=None,
        destination=None,
        inherited=False,
        status="configured",
    ):
        if len(self.rows) >= MAX_ROUTES:
            raise _LimitReached
        if not self.active(source) or (table and not self.active(table)):
            status = "unknown"
        if status == "configured" and (not self.active(target) or target == source):
            status = "unknown"
        self.rows.append(
            {
                "source": source,
                "target": target,
                "table": table,
                "destination": destination,
                "kind": kind,
                "status": status,
                "inherited": inherited,
            }
        )
        if status != "configured":
            return
        key = (source, target, kind)
        if key in self.seen:
            return
        self.seen.add(key)
        relation = "DNS" if kind == "DNS" else "ROUTE"
        self.result["edges"].append(
            {
                "id": "network-" + hashlib.sha256(repr(key).encode()).hexdigest()[:24],
                "source_id": source,
                "target_id": target,
                "kind": relation,
                "operation": kind,
                "status": "conditional",
                "rule_id": "network." + relation.lower(),
                "origin": "automatic",
                "evidence_ids": [],
                "reference": None,
            }
        )

    def table(self, value):
        # The VPC attribute is an ID of the *default* table, not of the VPC itself.
        if isinstance(value, Target) and value.attribute in (
            "default_route_table_id",
            "terraform:default_route_table_id",
        ):
            rows = self.defaults.get(value.id, [])
            return rows[0] if len(rows) == 1 else None
        return self.ref(value, TABLE)

    def compatible(self, *ids):
        # A missing field need not invalidate a direct reference. An explicitly
        # supplied but invalid owner must never be treated as if omitted.
        owners = {self.owners[i] for i in ids if i in self.owners}
        return not owners or (len(owners) == 1 and self.active(*owners))

    def associations(self):
        explicit = defaultdict(list)
        mains = defaultdict(list)
        uncertain = set()
        for i, p in self.props.items():
            if self.types[i] == TABLE and "defaultroutetableid" in p:
                value = p["defaultroutetableid"]
                self.owners[i] = None
                if (
                    isinstance(value, Target)
                    and self.types.get(value.id) == VPC
                    and value.attribute
                    in ("default_route_table_id", "terraform:default_route_table_id")
                ):
                    self.owners[i] = value.id
                    self.defaults[value.id].append(i)
            elif "vpcid" in p and self.types[i] != PEERING:
                self.owners[i] = self.ref(p.get("vpcid"), VPC)
        for i, p in self.props.items():
            if self.types[i] == NAT and "subnetid" in p:
                subnet = self.ref(p["subnetid"], SUBNET)
                if not self.active(subnet) or subnet in self.owners:
                    self.owners[i] = self.owners.get(subnet) if self.active(subnet) else None
            if self.types[i] not in (ASSOCIATION, MAIN):
                continue
            table = self.table(p.get("routetableid"))
            candidate = table if self.active(i) else None
            if self.types[i] == MAIN:
                if vpc := self.owners.get(i):
                    mains[vpc].append(candidate)
                else:
                    uncertain.add(self.owners.get(table))
            elif subnet := self.ref(p.get("subnetid"), SUBNET):
                explicit[subnet].append(candidate)
            elif "gatewayid" not in p or "subnetid" in p:
                # An opaque subnet choice can override an otherwise inherited
                # table within the VPC. Preserve proven explicit associations.
                uncertain.add(self.owners.get(table))
        for subnet in self.props:
            if self.types[subnet] != SUBNET:
                continue
            vpc = self.owners.get(subnet)
            inherited = subnet not in explicit
            choices = explicit.get(subnet)
            if inherited:
                if not self.active(vpc):
                    continue
                if vpc in uncertain or None in uncertain:
                    self.record(subnet, None, "TABLE", status="unknown")
                    continue
                choices = mains.get(vpc, self.defaults.get(vpc))
            if not choices:
                continue
            table = choices[0] if len(choices) == 1 else None
            if not table or not self.compatible(subnet, table):
                self.record(subnet, None, "TABLE", status="unknown")
                continue
            self.bindings[table].append((subnet, inherited))

    def via(self, owner, table, target, kind, destination=None, valid=True):
        # A table with no proven association must never be expanded to all subnets of the VPC.
        for source, inherited in self.bindings.get(table, [(table or owner, False)]):
            self.record(
                source,
                target,
                kind,
                table=table,
                destination=destination,
                inherited=inherited,
                status="configured"
                if table and valid and self.active(owner) and self.compatible(source, table, target)
                else "unknown",
            )

    def route(self, owner, table, p):
        destination = _cidr(p)
        targets = [(self.ref(p[k], t), kind) for k, (kind, t) in TARGETS.items() if k in p]
        target, kind = targets[0] if len(targets) == 1 else (None, "UNKNOWN")
        self.via(owner, table, target, kind, destination, valid=bool(destination))

    def transit(self, owner, p):
        table = self.ref(p.get("transitgatewayroutetableid"), TRANSIT_TABLE)
        target = self.ref(p.get("transitgatewayattachmentid"), *ATTACHMENTS)
        destination = _cidr(p)
        status = "unknown"
        if table and destination and self.active(owner):
            if p.get("blackhole") is True and "transitgatewayattachmentid" not in p:
                status = "blocked"
            elif target and p.get("blackhole", False) is False:
                left = self.ref(self.props[table].get("transitgatewayid"), TRANSIT)
                right = self.ref(self.props[target].get("transitgatewayid"), TRANSIT)
                if (
                    ("transitgatewayid" not in self.props[table] or self.active(left))
                    and ("transitgatewayid" not in self.props[target] or self.active(right))
                    and not (left and right and left != right)
                ):
                    status = "configured"
        self.record(
            table or owner, target, "TGW", table=table, destination=destination, status=status
        )

    def endpoint(self, owner, p):
        inline = self.types[owner] == ENDPOINT
        endpoint = owner if inline else self.ref(p.get("vpcendpointid"), ENDPOINT)
        kind = self.props.get(endpoint, {}).get("vpcendpointtype", "Gateway")
        tables = (
            _items(p.get("routetableids"))
            if inline
            else [p["routetableid"]]
            if "routetableid" in p
            else []
        )
        subnets = (
            _items(p.get("subnetids")) if inline else [p["subnetid"]] if "subnetid" in p else []
        )
        for value in tables:
            self.via(owner, self.table(value), endpoint, "VPCE", valid=kind == "Gateway")
        for value in subnets:
            source = self.ref(value, SUBNET)
            self.record(
                source or owner,
                endpoint,
                "VPCE",
                status="configured"
                if source
                and self.active(owner)
                and self.compatible(source, endpoint)
                and kind in ("Interface", "GatewayLoadBalancer")
                else "unknown",
            )

    def routes(self):
        self.associations()
        for i, p in self.props.items():
            kind = self.types[i]
            if kind == ROUTE:
                self.route(i, self.table(p.get("routetableid")), p)
            elif kind == TABLE:
                for item in _items(p.get("route")):
                    if isinstance(item, dict):
                        self.route(i, i, item)
            elif kind in (ENDPOINT, EP_TABLE, EP_SUBNET):
                self.endpoint(i, p)
            elif kind == TRANSIT_ROUTE:
                self.transit(i, p)

    def dns(self):
        index = defaultdict(list)
        for i, n in self.nodes.items():
            if n.get("dns_key"):
                index[n["dns_key"]].append(i)
        for i, p in self.props.items():
            if self.types[i] not in (RECORD, GROUP):
                continue
            for record in [p] if self.types[i] == RECORD else _items(p.get("recordsets")):
                if not isinstance(record, dict) or record.get("type") not in ("A", "AAAA", "CNAME"):
                    continue
                alias = record.get("aliastarget")
                if not alias and _items(record.get("alias")):
                    alias = record["alias"][0]
                if isinstance(alias, dict):
                    values = [alias.get("dnsname", alias.get("name"))]
                else:
                    values = _items(record.get("resourcerecords", record.get("records")))
                for value in values:
                    target = None
                    if isinstance(value, Target) and value.id in self.types:
                        attr = (
                            (value.attribute or "")
                            .removeprefix("terraform:")
                            .lower()
                            .replace("_", "")
                        )
                        if attr in DNS_ATTRIBUTES.get(self.types[value.id], ()):
                            target = value.id
                    elif isinstance(value, str) and (alias or record.get("type") == "CNAME"):
                        key = hashlib.sha256(value.lower().rstrip(".").encode()).hexdigest()
                        matches = index.get(key, [])
                        if len(matches) == 1:
                            target = matches[0]
                    else:
                        continue
                    self.record(i, target, "DNS")


def routes(graph, result):
    analysis = _Routing(graph, result)
    try:
        analysis.routes()
        analysis.dns()
    except _LimitReached:
        result["metadata"]["partial"] = True
        result["diagnostics"].append(
            {"code": "NETWORK_ROUTES_LIMIT", "severity": "warning", "scope": "network"}
        )
