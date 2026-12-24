import json

from archscope.analysis import analyze_project


def test_policy_facts_and_references(tmp_path):
    (tmp_path / "main.yaml").write_text("""Resources:
  Vpc: {Type: 'AWS::EC2::VPC', Properties: {CidrBlock: 10.0.0.0/16}}
  Client: {Type: 'AWS::EC2::SecurityGroup', Properties: {VpcId: !Ref Vpc}}
  DB:
    Type: AWS::EC2::SecurityGroup
    Properties:
      VpcId: !Ref Vpc
      SecurityGroupIngress:
        - {SourceSecurityGroupId: !Ref Client, IpProtocol: tcp, FromPort: 5432, ToPort: 5432}
        - {CidrIp: 10.0.0.0/16, IpProtocol: 6, FromPort: 443, ToPort: 443}
  Allow:
    Type: AWS::EC2::SecurityGroupEgress
    Properties:
      GroupId: !Ref Client
      DestinationSecurityGroupId: !Ref DB
      IpProtocol: tcp
      FromPort: 5432
      ToPort: 5432
  Private:
    Type: AWS::EC2::Subnet
    Properties: {CidrBlock: 10.0.1.0/24,VpcId: !Ref Vpc}
  ACL:
    Type: AWS::EC2::NetworkAcl
    Properties: {VpcId: !Ref Vpc}
  Link:
    Type: AWS::EC2::SubnetNetworkAclAssociation
    Properties: {SubnetId: !Ref Private, NetworkAclId: !Ref ACL}
  Block:
    Type: AWS::EC2::NetworkAclEntry
    Properties:
      Protocol: 6
      NetworkAclId: !Ref ACL
      RuleNumber: 110
      Egress: true
      CidrBlock: 10.1.0.0/16
      RuleAction: deny
      PortRange: {From: 443, To: 443}
""")
    graph = analyze_project(tmp_path, None)
    data = graph["network"]
    ids = {n["logical_id"]: key for key, n in graph["nodes"].items()}
    rules = {r["source"].split("#")[-1]: r for r in data["rules"]}
    assert not data["groups"][ids["Client"]].get("defaultEgress")
    assert data["groups"][ids["DB"]]["defaultEgress"]
    assert data["subnets"][ids["Private"]]["acl"] == ids["ACL"]
    assert rules["Allow"]["peer"] == ids["DB"]
    assert rules["Block"]["number"] == 110
    assert rules["Block"]["start"] == 443
    assert rules["Block"]["action"] == "deny" and rules["Block"]["direction"] == "out"
    assert len(data["rules"]) == 4
    assert [
        (e["source_id"], e["target_id"], e["status"])
        for e in graph["edges"]
        if e["kind"] == "SG_RULE"
    ] == [(ids["Client"], ids["DB"], "conditional")]


def test_tf_rules_and_opaque_input(tmp_path):
    (tmp_path / "main.tf").write_text("""resource "aws_security_group" "a" {
 ingress {
  protocol="TCP"
  from_port=8080
  to_port=8081
  cidr_blocks=["10.0.0.0/8"]
  description="SENSITIVE_DESC"
 }
 egress {
  protocol="-1"
  cidr_blocks=["0.0.0.0/0"]
 }
}
resource "aws_security_group" "b" {}
resource "aws_vpc_security_group_ingress_rule" "db" {
  security_group_id=aws_security_group.b.id
  referenced_security_group_id=aws_security_group.a.id
  ip_protocol="tcp"
  from_port=3306
  to_port=3306
}
resource "aws_network_acl" "acl" {
 ingress {
    rule_no=120
    cidr_block="192.0.2.0/24"
    protocol="-1"
    action="deny"
 }
}
""")
    g = analyze_project(tmp_path, None)
    data = g["network"]
    assert "SENSITIVE_DESC" not in json.dumps(data)
    assert len(data["rules"]) == 4
    assert any(r.get("end") == 8081 and r.get("cidr") == "10.0.0.0/8" for r in data["rules"])
    assert any(r.get("number") == 120 and r.get("action") == "deny" for r in data["rules"])
    assert any(
        r.get("peer", "").endswith("aws_security_group.a") and r.get("start") == 3306
        for r in data["rules"]
    )


def test_unresolved_sg_is_not_a_known_allow(tmp_path):
    (tmp_path / "main.yaml").write_text("""Parameters:
  Remote: {Type: String}
Resources:
  Web:
    Type: AWS::EC2::SecurityGroup
    Properties:
      SecurityGroupIngress:
        - {CidrIp: !Ref Remote, IpProtocol: tcp, FromPort: 80, ToPort: 80}
        - {CidrIp: bad, IpProtocol: '-1'}
""")
    g = analyze_project(tmp_path, None)
    assert next(iter(g["network"]["groups"].values()))["partial"]
    assert all(r["action"] == "unknown" for r in g["network"]["rules"])


def test_group_reference_requires_the_id_attribute(tmp_path):
    (tmp_path / "main.yaml").write_text("""Resources:
  Vpc: {Type: AWS::EC2::VPC}
  Client: {Type: AWS::EC2::SecurityGroup, Properties: {VpcId: !Ref Vpc}}
  Server:
    Type: AWS::EC2::SecurityGroup
    Properties:
      VpcId: !Ref Vpc
      SecurityGroupIngress:
        - {SourceSecurityGroupId: !GetAtt Client.GroupId, IpProtocol: tcp, FromPort: 443, ToPort: 443}
        - {SourceSecurityGroupId: !GetAtt Client.VpcId, IpProtocol: udp, FromPort: 53, ToPort: 53}
  WrongOwner:
    Type: AWS::EC2::SecurityGroupEgress
    Properties: {GroupId: !GetAtt Server.VpcId, CidrIp: 10.0.0.0/8, IpProtocol: -1}
""")
    graph = analyze_project(tmp_path, None)
    rules = {r["protocol"]: r for r in graph["network"]["rules"]}
    assert set(rules) == {"TCP", "UDP"}
    assert rules["TCP"]["peer"].endswith("#Client")
    assert rules["UDP"]["action"] == "unknown" and "peer" not in rules["UDP"]
    assert [e["operation"] for e in graph["edges"] if e["kind"] == "SG_RULE"] == ["TCP"]


def test_tf_security_group_arn_cannot_identify_peer(tmp_path):
    (tmp_path / "main.tf").write_text("""resource "aws_security_group" "client" {}
resource "aws_security_group" "server" {}
resource "aws_vpc_security_group_ingress_rule" "allow" {
  security_group_id = aws_security_group.server.id
  referenced_security_group_id = aws_security_group.client.arn
  ip_protocol = "-1"
}""")
    graph = analyze_project(tmp_path, None)
    (rule,) = graph["network"]["rules"]
    assert rule["action"] == "unknown" and "peer" not in rule
    assert not any(e["kind"] == "SG_RULE" for e in graph["edges"])


def test_acl_association_requires_compatible_vpc(tmp_path):
    (tmp_path / "main.yaml").write_text("""Resources:
  A: {Type: AWS::EC2::VPC}
  B: {Type: AWS::EC2::VPC}
  Subnet: {Type: AWS::EC2::Subnet, Properties: {VpcId: !Ref A}}
  ACL: {Type: AWS::EC2::NetworkAcl, Properties: {VpcId: !Ref B}}
  Binding:
    Type: AWS::EC2::SubnetNetworkAclAssociation
    Properties: {SubnetId: !Ref Subnet, NetworkAclId: !Ref ACL}
""")
    network = analyze_project(tmp_path, None)["network"]
    (subnet,) = network["subnets"].values()
    assert "acl" not in subnet
