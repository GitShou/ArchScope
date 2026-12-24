import json

from archscope.adapters import parse


def analyze(tmp_path, text, tf=False):
    source = tmp_path / ("main.tf" if tf else "main.yaml")
    source.write_text(text, encoding="utf-8")
    root = ("main", "terraform", tmp_path) if tf else ("main", "cfn", source)
    return parse(tmp_path, [root])


def match(data, name, kind):
    return [
        row
        for row in data["network"]["routes"]
        if row["source"].endswith("#" + name) and row["kind"] == kind
    ]


def links(data, kind="ROUTE"):
    return {
        (e["source_id"].split("#")[-1], e["target_id"].split("#")[-1])
        for e in data["edges"]
        if e["kind"] == kind
    }


SUBNET = """Resources:
  V: {Type: AWS::EC2::VPC}
  S: {Type: AWS::EC2::Subnet, Properties: {VpcId: !Ref V}}
  T: {Type: AWS::EC2::RouteTable, Properties: {VpcId: !Ref V}}
  A:
    Type: AWS::EC2::SubnetRouteTableAssociation
    Properties: {RouteTableId: !Ref T, SubnetId: !Ref S}
"""


def test_cfn_routes_need_local_target_and_cidr(tmp_path):
    data = analyze(
        tmp_path,
        SUBNET
        + """
  N: {Type: AWS::EC2::NatGateway}
  R:
    Type: AWS::EC2::Route
    Properties: {RouteTableId: !Ref T, DestinationCidrBlock: 0.0.0.0/0, NatGatewayId: !Ref N}
  I:
    Type: AWS::EC2::Route
    Properties: {RouteTableId: !Ref T, DestinationCidrBlock: 10.0.0.0/8, GatewayId: igw-external}
  P:
    Type: AWS::EC2::Route
    Properties: {RouteTableId: !Ref T, DestinationCidrBlock: invalid, VpcPeeringConnectionId: !Ref S}
  E:
    Type: AWS::EC2::VPCEndpoint
    Properties: {RouteTableIds: [!Ref T], VpcId: !Ref V}
""",
    )
    assert links(data) == {("S", "N"), ("S", "E")}
    assert all(e["status"] == "conditional" for e in data["edges"] if e["kind"] == "ROUTE")
    (route,) = match(data, "S", "NAT")
    assert route["table"].endswith("#T") and route["status"] == "configured"
    assert route["destination"] == "0.0.0.0/0" and not route["inherited"]
    assert match(data, "S", "IGW")[0]["status"] == "unknown"
    assert match(data, "S", "PEERING")[0]["destination"] is None


TABLES = """
resource "aws_vpc" "v" {}
resource "aws_subnet" "inherited" {vpc_id=aws_vpc.v.id}
resource "aws_subnet" "explicit" {vpc_id=aws_vpc.v.id}
resource "aws_default_route_table" "t" {
  default_route_table_id=aws_vpc.v.default_route_table_id
  route {cidr_block="0.0.0.0/0" gateway_id=aws_internet_gateway.i.id}
}
resource "aws_internet_gateway" "i" { vpc_id=aws_vpc.v.id }
resource "aws_route_table" "custom" {vpc_id=aws_vpc.v.id}
resource "aws_route" "r" {
  route_table_id=aws_route_table.custom.id
  destination_ipv6_cidr_block="::/0"
  egress_only_gateway_id=aws_egress_only_internet_gateway.eg.id
}
resource "aws_egress_only_internet_gateway" "eg" {vpc_id=aws_vpc.v.id}
resource "aws_route_table_association" "a" {
 subnet_id=aws_subnet.explicit.id
 route_table_id=aws_route_table.custom.id
}
"""


def test_tf_default_inheritance_and_explicit_override(tmp_path):
    data = analyze(
        tmp_path,
        TABLES
        + """
resource "aws_vpc_endpoint" "x" {
 vpc_endpoint_type="Interface"
 subnet_ids=[aws_subnet.explicit.id]
}
resource "aws_vpc_endpoint" "y" {}
resource "aws_vpc_endpoint_route_table_association" "ep" {
 vpc_endpoint_id=aws_vpc_endpoint.y.id
 route_table_id=aws_default_route_table.t.id
}""",
        True,
    )
    assert links(data) == {
        ("aws_subnet.inherited", "aws_internet_gateway.i"),
        ("aws_subnet.inherited", "aws_vpc_endpoint.y"),
        ("aws_subnet.explicit", "aws_egress_only_internet_gateway.eg"),
        ("aws_subnet.explicit", "aws_vpc_endpoint.x"),
    }
    assert match(data, "aws_subnet.inherited", "IGW")[0]["inherited"]
    assert match(data, "aws_subnet.explicit", "EIGW")[0]["destination"] == "::/0"


def test_tf_explicit_main_precedes_default_and_ambiguous_is_unknown(tmp_path):
    change = """
resource "aws_main_route_table_association" "a" {
 vpc_id=aws_vpc.v.id
 route_table_id=aws_route_table.custom.id
}"""
    data = analyze(tmp_path, TABLES + change, True)
    assert not match(data, "aws_subnet.inherited", "IGW")
    assert match(data, "aws_subnet.inherited", "EIGW")[0]["inherited"]
    data = analyze(
        tmp_path,
        TABLES
        + change
        + """
resource "aws_route_table_association" "b" {
 subnet_id=aws_subnet.explicit.id
 route_table_id=aws_default_route_table.t.id
}""",
        True,
    )
    assert all(a != "aws_subnet.explicit" for a, b in links(data))
    assert match(data, "aws_subnet.explicit", "TABLE")[0]["status"] == "unknown"


def test_transit_peering_and_explicit_blackhole(tmp_path):
    data = analyze(
        tmp_path,
        SUBNET
        + """
  X: {Type: AWS::EC2::TransitGateway}
  B: {Type: AWS::EC2::TransitGatewayRouteTable, Properties: {TransitGatewayId: !Ref X}}
  C: {Type: AWS::EC2::TransitGatewayAttachment, Properties: {TransitGatewayId: !Ref X, VpcId: !Ref V, SubnetIds: [!Ref S]}}
  P: {Type: AWS::EC2::VPCPeeringConnection}
  Transit:
    Type: AWS::EC2::Route
    Properties: {RouteTableId: !Ref T, DestinationCidrBlock: 10.0.0.0/8, TransitGatewayId: !Ref X}
  Peer:
    Type: AWS::EC2::Route
    Properties: {RouteTableId: !Ref T, DestinationCidrBlock: 172.16.0.0/12, VpcPeeringConnectionId: !Ref P}
  Forward:
    Type: AWS::EC2::TransitGatewayRoute
    Properties: {TransitGatewayRouteTableId: !Ref B, DestinationCidrBlock: 10.1.0.0/16, TransitGatewayAttachmentId: !Ref C}
  Blackhole:
    Type: AWS::EC2::TransitGatewayRoute
    Properties: {TransitGatewayRouteTableId: !Ref B, DestinationCidrBlock: 10.2.0.0/16, Blackhole: true}
""",
    )
    assert {("S", "X"), ("S", "P"), ("B", "C")} <= links(data)
    (blocked,) = [row for row in data["network"]["routes"] if row["status"] == "blocked"]
    assert blocked["target"] is None and blocked["destination"] == "10.2.0.0/16"


def test_dns_reference_and_unique_cname_only(tmp_path):
    source = """Resources:
  L: {Type: AWS::ElasticLoadBalancingV2::LoadBalancer}
  D:
    Type: AWS::Route53::RecordSet
    Properties:
      Type: A
      Name: sample.example
      AliasTarget: {DNSName: !GetAtt L.DNSName}
  Alias:
    Type: AWS::Route53::RecordSet
    Properties: {Type: CNAME, Name: api.example, ResourceRecords: [Sample.Example.]}
  Other:
    Type: AWS::Route53::RecordSet
    Properties: {Type: TXT, Name: unrelated.example, ResourceRecords: [sample.example]}
"""
    data = analyze(tmp_path, source)
    assert links(data, "DNS") == {("D", "L"), ("Alias", "D")}
    assert "sample.example" not in json.dumps(data["network"]["routes"])
    data = analyze(
        tmp_path,
        source
        + """
  Duplicate:
    Type: AWS::Route53::RecordSet
    Properties: {Type: AAAA, Name: sample.example, ResourceRecords: ["::1"]}
""",
    )
    assert links(data, "DNS") == {("D", "L")}
    assert match(data, "Alias", "DNS")[0]["status"] == "unknown"


def test_vpc_endpoint_rejects_foreign_subnet_and_route_table(tmp_path):
    data = analyze(
        tmp_path,
        SUBNET
        + """
  V2: {Type: AWS::EC2::VPC}
  E:
    Type: AWS::EC2::VPCEndpoint
    Properties: {VpcId: !Ref V2, VpcEndpointType: Interface, SubnetIds: [!Ref S]}
  G:
    Type: AWS::EC2::VPCEndpoint
    Properties: {VpcId: !Ref V2, RouteTableIds: [!Ref T]}
""",
    )
    assert not links(data)
    assert [row["status"] for row in match(data, "S", "VPCE")] == ["unknown", "unknown"]


def test_unknown_subnet_association_only_taints_inheritance_in_its_vpc(tmp_path):
    data = analyze(
        tmp_path,
        TABLES
        + """
variable "swap" {}
variable "other" {}
resource "aws_route_table_association" "unknown" {
  route_table_id=aws_route_table.custom.id
  subnet_id=var.swap ? aws_subnet.inherited.id : var.other
}
resource "aws_vpc" "other" {}
resource "aws_subnet" "ok" {vpc_id=aws_vpc.other.id}
resource "aws_internet_gateway" "other" {vpc_id=aws_vpc.other.id}
resource "aws_default_route_table" "other" {
 default_route_table_id=aws_vpc.other.default_route_table_id
 route {cidr_block="0.0.0.0/0" gateway_id=aws_internet_gateway.other.id}
}""",
        True,
    )
    assert not match(data, "aws_subnet.inherited", "IGW")
    assert match(data, "aws_subnet.inherited", "TABLE")[0]["status"] == "unknown"
    assert match(data, "aws_subnet.ok", "IGW")[0]["status"] == "configured"
    assert match(data, "aws_subnet.explicit", "EIGW")[0]["status"] == "configured"


def test_invalid_reference_attributes_do_not_bind(tmp_path):
    data = analyze(
        tmp_path,
        SUBNET
        + """
  E:
    Type: AWS::EC2::VPCEndpoint
    Properties: {VpcId: !GetAtt V.CidrBlock, VpcEndpointType: Interface, SubnetIds: [!Ref S]}
  N:
    Type: AWS::EC2::NatGateway
    Properties: {SubnetId: !GetAtt S.AvailabilityZone}
  R:
    Type: AWS::EC2::Route
    Properties: {RouteTableId: !Ref T, DestinationCidrBlock: 0.0.0.0/0, NatGatewayId: !Ref N}
  I:
    Type: AWS::EC2::Route
    Properties: {RouteTableId: !Ref T, DestinationCidrBlock: 10.0.0.0/8, NatGatewayId: !GetAtt N.PublicIp}
  D:
    Type: AWS::Route53::RecordSet
    Properties: {Type: A, Name: site.example, AliasTarget: {DNSName: !GetAtt S.DNSName}}
""",
    )
    assert not links(data)
    assert not links(data, "DNS")
    assert all(r["status"] == "unknown" for r in data["network"]["routes"])
