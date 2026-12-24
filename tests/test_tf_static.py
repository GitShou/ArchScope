import json

import pytest

from archscope.analysis import analyze_project
from archscope.mapping import instances, plan_hints


def graph(tmp_path, text, child=None):
    (tmp_path / "main.tf").write_text(text, encoding="utf-8")
    if child:
        directory = tmp_path / "child"
        directory.mkdir(exist_ok=True)
        (directory / "main.tf").write_text(child, encoding="utf-8")
    return analyze_project(tmp_path, None)


def node(data, name):
    return next(n for n in data["nodes"].values() if n["logical_id"] == name)


def ids(data, name):
    rows = node(data, name)["tf_instances"]
    assert [r["index"] for r in rows] == list(range(len(rows)))
    return [r["id"] for r in rows]


def test_count_variables_locals_splats_functions(tmp_path):
    (tmp_path / "terraform.tfvars.json").write_text('{"items":["first","second","third"]}')
    data = graph(
        tmp_path,
        """variable "items" {default = []}
locals {
  active = [for v in var.items : upper(v) if v != "third"]
  total = length(local.active)
}
resource "aws_vpc" "v" {count=local.total}
resource "aws_subnet" "s" {
  count = local.total > 0 ? local.total : 0
  vpc_id = element(aws_vpc.v[*].id, count.index)
}""",
    )
    sources, targets = ids(data, "aws_subnet.s"), ids(data, "aws_vpc.v")
    assert len(sources) == len(targets) == 2
    assert [e["tf_pairs"] for e in data["edges"]] == [
        [{"from": a, "to": b} for a, b in zip(sources, targets, strict=True)]
    ]


def test_select_known_branch_and_reject_missing_index(tmp_path):
    data = graph(
        tmp_path,
        """variable "active" {default = false}
resource "aws_vpc" "left" {}
resource "aws_vpc" "right" {}
resource "aws_subnet" "s" {
 vpc_id = var.active ? aws_vpc.left.id : aws_vpc.right.id
}""",
    )
    assert [e["target_id"] for e in data["edges"]] == [node(data, "aws_vpc.right")["id"]]
    data = graph(
        tmp_path,
        """resource "aws_vpc" "v" { count=2 }
resource "aws_subnet" "s" { vpc_id=aws_vpc.v[4].id }""",
    )
    assert not data["edges"]
    assert any(d.get("reason") == "invalid_index" for d in data["diagnostics"])


def test_dynamic_blocks_and_private_keys(tmp_path):
    (tmp_path / "terraform.tfvars").write_text("items = {hidden_alpha=1, hidden_beta=2}")
    data = graph(
        tmp_path,
        """variable "items" {}
locals { keys = toset(keys(var.items)) }
resource "aws_security_group" "sg" { for_each = local.keys }
resource "aws_security_group" "other" {
 dynamic "ingress" {
  for_each = {for k,v in var.items : k=>v if v==2}
  iterator = member
  content { security_groups=[aws_security_group.sg[member.key].id] }
 }
 dynamic "egress" {
  for_each = []
  content { security_groups=[aws_security_group.unused.id] }
 }
}
resource "aws_security_group" "unused" {}""",
    )
    assert "hidden_" not in json.dumps(data)
    targets = ids(data, "aws_security_group.sg")
    source = node(data, "aws_security_group.other")
    assert len(targets) == 2
    assert [e["tf_pairs"] for e in data["edges"]] == [[{"from": source["id"], "to": targets[1]}]]


def test_nested_module_instances_and_plan_keys(tmp_path):
    values = {"a.1": 1, 'b"][': 2}
    (tmp_path / "terraform.tfvars.json").write_text(json.dumps({"items": values}))
    data = graph(
        tmp_path,
        """variable "items" {}
resource "aws_vpc" "v" {for_each = var.items}
module "child" {
 source="./child"
 for_each = var.items
 vpc=aws_vpc.v[each.key].id
}
resource "aws_instance" "web" {
 for_each=var.items
 subnet_id=module.child[each.key].subnet
}""",
        """variable "vpc" {}
resource "aws_subnet" "sub" {vpc_id=var.vpc}
output "subnet" {value=aws_subnet.sub.id}
""",
    )
    source, middle, target = [
        ids(data, name) for name in ("aws_instance.web", "aws_subnet.sub", "aws_vpc.v")
    ]
    assert len(source) == len(middle) == len(target) == 2
    pairs = {(p["from"], p["to"]) for e in data["edges"] for p in e["tf_pairs"]}
    assert pairs == set(zip(source, middle, strict=True)) | set(zip(middle, target, strict=True))
    plan = {f"module.child[{json.dumps(key)}].aws_subnet.sub": str(v) for key, v in values.items()}
    nodes, pins, owners = instances(data["nodes"], {}, plan)
    assert {nodes[k]["tf_instance_id"]: pins[k] for k in owners} == dict(
        zip(middle, ["1", "2"], strict=True)
    )


@pytest.mark.parametrize(
    "expr,reason",
    [
        ("100000000", "expansion_limit"),
        ("var.unknown", "missing_variable"),
        ("local.loop", "cycle"),
        ('file("missing")', "unsupported_function"),
    ],
)
def test_unresolved_reasons_are_bounded(tmp_path, expr, reason):
    data = graph(
        tmp_path, 'locals {loop=local.loop}\nresource "aws_instance" "x" {count=' + expr + "}"
    )
    assert not node(data, "aws_instance.x").get("tf_instances")
    assert any(d.get("reason") == reason for d in data["diagnostics"])


def test_relative_child_plan_and_duplicate_addresses():
    block = {
        "mode": "managed",
        "type": "aws_instance",
        "address": "aws_instance.x[0]",
        "values": {"id": "i-1"},
    }
    module = {"address": 'module.outer[0].module.inner["a.b"]', "resources": [block]}
    plan = {"planned_values": {"root_module": {"child_modules": [module]}}}
    address = module["address"] + "." + block["address"]
    assert plan_hints(plan) == {address: "i-1"}
    module["resources"].append(dict(block, address=address, values={"id": "i-2"}))
    assert address not in plan_hints(plan)


def test_unknown_selection_keeps_only_block_hint(tmp_path):
    data = graph(
        tmp_path,
        """
variable "index" {}
resource "aws_vpc" "v" {count=2}
resource "aws_subnet" "s" {vpc_id=aws_vpc.v[var.index].id}
resource "aws_instance" "mixed" { subnet_ids=[aws_vpc.v[var.index].id,aws_vpc.v[1].id] }
""",
    )
    vpcs = ids(data, "aws_vpc.v")
    pairs = {
        edge["source_id"]: edge["tf_pairs"]
        for edge in data["edges"]
        if edge["target_id"] == node(data, "aws_vpc.v")["id"]
    }
    assert pairs[node(data, "aws_subnet.s")["id"]] == []
    mixed = node(data, "aws_instance.mixed")["id"]
    assert pairs[mixed] == [{"from": mixed, "to": vpcs[1]}]
    assert any(d.get("reason") == "unknown_index" for d in data["diagnostics"])


def test_zero_count_and_empty_module_are_explicit(tmp_path):
    data = graph(
        tmp_path,
        """
resource "aws_vpc" "v" {count=length([])}
resource "aws_subnet" "s" {for_each=toset([])}
resource "aws_instance" "x" {count=0}
module "child" {
  source="./child"
  count=length([])
}""",
        """resource "aws_s3_bucket" "empty" {}""",
    )
    for name in ("aws_vpc.v", "aws_subnet.s", "aws_instance.x", "aws_s3_bucket.empty"):
        assert ids(data, name) == []


def test_descending_range_and_typed_equality(tmp_path):
    data = graph(
        tmp_path,
        """
resource "aws_vpc" "v" {count=length(range(3,1))}
resource "aws_subnet" "s" {count=false==0 ? 9 : length(range(-2))}
resource "aws_instance" "x" {count=true!=1 ? 1 : 22}
""",
    )
    assert len(ids(data, "aws_vpc.v")) == 2
    assert len(ids(data, "aws_subnet.s")) == 2
    assert len(ids(data, "aws_instance.x")) == 1


def test_empty_dynamic_references_do_not_reappear_as_service_links(tmp_path):
    data = graph(
        tmp_path,
        """resource "aws_subnet" "s" {}
resource "aws_opensearch_domain" "d" {
 dynamic "vpc_options" {
  for_each=[]
  content {subnet_ids=[aws_subnet.s.id]}
 }
}
resource "aws_ssm_document" "d" {}
resource "aws_instance" "i" {}
resource "aws_ssm_association" "a" {
 name=aws_ssm_document.d.name
 dynamic "targets" {
  for_each=[]
  content {key="InstanceIds" values=[aws_instance.i.id]}
 }
}
resource "aws_ssm_parameter" "p" {name="/a" type="String" value="SAFE"}
resource "aws_lambda_function" "l" {
 dynamic "environment" {
  for_each=[]
  content {variables={FLAG=aws_ssm_parameter.p.value}}
 }
}""",
    )
    live = {
        (e["source_id"].split("#")[-1], e["target_id"].split("#")[-1])
        for e in data["edges"]
        if e["status"] != "inactive"
    }
    assert live == {("aws_ssm_association.a", "aws_ssm_document.d")}
    assert sum(r["status"] == "inactive" for r in data["references"].values()) == 3


def test_same_reference_in_distinct_dynamic_declarations(tmp_path):
    data = graph(
        tmp_path,
        """
resource "aws_instance" "i" {}
resource "aws_ssm_association" "a" {
 dynamic "targets" {
  for_each=[]
  content {key="InstanceIds" values=[aws_instance.i.id]}
 }
 dynamic "targets" {
  for_each=[1]
  content {key="InstanceIds" values=[aws_instance.i.id]}
 }
}""",
    )
    assert sorted(r["status"] for r in data["references"].values()) == ["conditional", "inactive"]
    assert len([e for e in data["edges"] if e["kind"] == "DEPENDENCY"]) == 1
    assert all(e["status"] == "conditional" for e in data["edges"])


def test_resolver_scheduler_edges_and_refs_are_inactive_for_zero_instances(tmp_path):
    data = graph(
        tmp_path,
        """
resource "aws_lambda_function" "job" {}
resource "aws_scheduler_schedule" "disabled" {
 count=length([])
 target {arn=aws_lambda_function.job.arn}
}
resource "aws_scheduler_schedule" "active" {
 target {arn=aws_lambda_function.job.arn}
}
""",
    )
    disabled = node(data, "aws_scheduler_schedule.disabled")["id"]
    rows = [e for e in data["edges"] if e["source_id"] == disabled]
    assert rows and all(e["status"] == "inactive" for e in rows)
    assert all(
        r["status"] == "inactive"
        for r in data["references"].values()
        if r["source_entity"] == disabled
    )
    assert any(e["kind"] == "EVENT" and e["status"] == "confirmed" for e in data["edges"])


def test_plan_canonical_equivalence_and_conflicts():
    nodes = {"x": {"input_type": "aws_instance", "logical_id": "aws_instance.x"}}
    plan = {'aws_instance.x["a"]': "id-a", r'aws_instance.x["\u0061"]': "id-b"}
    assert instances(nodes, {}, plan) == (nodes, {}, {})
    plan['aws_instance.x["a"]'] = "id-b"
    matched, pins, owners = instances(nodes, {}, plan)
    assert len(matched) == len(pins) == len(owners) == 1
