from archscope.cli import analyze_project


def pairs(base):
    g = analyze_project(base, None)
    return {
        (x["source_id"].split("#")[1], x["target_id"].split("#")[1], x["status"])
        for x in g["edges"]
    }


def test_expr(tmp_path):
    (tmp_path / "main.tf").write_text("""resource "aws_vpc" "main" {count = 2}
resource "aws_vpc" "off" {count=0}
locals {ids = aws_vpc.main[*].id}
resource "aws_subnet" "web" {
  count=2
  vpc_id=element(local.ids,count.index)
  other=try(aws_vpc.off[0].id,null)
}
resource "aws_subnet" "other" {
  # aws_vpc.main[0].id
  tags={Name="aws_vpc.main[0].id"}
}
""")
    assert pairs(tmp_path) == {("aws_subnet.web", "aws_vpc.main", "conditional")}


def test_module(tmp_path):
    (tmp_path / "main.tf").write_text("""resource "aws_vpc" "main" {count=2}
module "child" {
 source="./child"
 vpc=aws_vpc.main[0].id
}
resource "aws_instance" "web" {subnet_id=try(module.child.ids[0],null)}
""")
    child = tmp_path / "child"
    child.mkdir()
    (child / "main.tf").write_text("""variable "vpc" {}
resource "aws_subnet" "private" {vpc_id=var.vpc}
output "ids" {value=aws_subnet.private[*].id}
""")
    assert pairs(tmp_path) == {
        ("aws_subnet.private", "aws_vpc.main", "conditional"),
        ("aws_instance.web", "aws_subnet.private", "conditional"),
    }


def test_static_cardinality(tmp_path):
    import json

    (tmp_path / "main.tf").write_text("""variable "n" {type=number}
variable "set" {}
resource "aws_instance" "web" {count=var.n}
resource "aws_instance" "direct" {count=12}
resource "aws_instance" "map" {for_each={a=1,b=2}}
resource "aws_instance" "set" {for_each=toset(["x","y","x"])}
resource "aws_instance" "fromvar" {for_each=var.set}
resource "aws_instance" "dynamic" {count=var.n+1}
""")
    (tmp_path / "terraform.tfvars").write_text('n=1\nset={private1="NEVER_EMIT",private2="v"}')
    (tmp_path / "test.auto.tfvars.json").write_text('{"n":3}')
    result = analyze_project(tmp_path, None)
    assert "NEVER_EMIT" not in json.dumps(result)
    counts = {
        n["logical_id"].split(".")[-1]: n.get("instance_count") for n in result["nodes"].values()
    }
    assert counts == {"web": 3, "direct": 12, "map": 2, "set": 2, "fromvar": 2, "dynamic": None}
    (tmp_path / "test.auto.tfvars.json").write_text("bad")
    result = analyze_project(tmp_path, None)
    assert any(d["code"] == "TF_VARS_SKIPPED" for d in result["diagnostics"])
    assert result["metadata"].get("partial")
    assert all(
        "instance_count" not in n
        for n in result["nodes"].values()
        if n["logical_id"] == "aws_instance.web"
    )


def test_invalid_variables_are_not_reused(tmp_path):
    from collections import OrderedDict
    from types import SimpleNamespace

    from archscope.jobs import current

    (tmp_path / "main.tf").write_text(
        'variable "n" {}\nresource "aws_instance" "web" { count=var.n }\n'
    )
    variables = tmp_path / "terraform.tfvars"
    variables.write_text("n = [")
    state = {"reused": 0, "analysed": 0}
    token = current.set((state, OrderedDict(), SimpleNamespace(check=lambda: None)))
    try:
        for _ in range(2):
            assert analyze_project(tmp_path, None)["metadata"].get("partial")
        assert state["reused"] == 0
        variables.write_text("n = 3")
        for _ in range(2):
            clean = analyze_project(tmp_path, None)
            assert not clean["metadata"].get("partial")
            assert next(iter(clean["nodes"].values()))["instance_count"] == 3
        assert state["reused"] == 1
    finally:
        current.reset(token)
