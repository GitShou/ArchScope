import json

import pytest

from archscope.analysis import analyze_project
from archscope.endpoints import extract
from archscope.integration_sources import docker_builds


@pytest.mark.parametrize(
    "command", ["cd api", "pushd api", "Set-Location -Path api", "if true; then cd api; fi"]
)
def test_script_build_context_stops_at_directory_change(command):
    text = "# cd test\ndocker build -t shop:test .\n" + command + "\ndocker build -t shop:prod .\n"
    rel = "scripts/release.ps1" if "Location" in command else "scripts/release.sh"
    assert [(key, build["line"]) for key, build in docker_builds(rel, text)] == [
        ("scripts/Dockerfile", 2)
    ]


def test_release_with_cd_never_deploys_unrelated_dockerfile(tmp_path):
    (tmp_path / "api").mkdir()
    (tmp_path / "api/Dockerfile").write_text("FROM api:latest")
    (tmp_path / "Dockerfile").write_text("FROM unrelated:latest")
    (tmp_path / "release.sh").write_text("cd api\ndocker build -t shop:prod .")
    (tmp_path / "main.yaml").write_text("""Resources:
  T:
    Type: AWS::ECS::TaskDefinition
    Properties: {ContainerDefinitions: [{Name: demo, Image: 'shop:prod'}]}
""")
    graph = analyze_project(tmp_path, None)
    assert not any(e["rule_id"] == "app.container_image" for e in graph["edges"])


def test_cfn_metadata_is_not_application_configuration(tmp_path):
    (tmp_path / "main.yaml").write_text("""Resources:
  LB: {Type: AWS::ElasticLoadBalancingV2::LoadBalancer}
  Host:
    Type: AWS::Route53::RecordSet
    Properties: {Name: service.test, Type: A, AliasTarget: {DNSName: !GetAtt LB.DNSName}}
Metadata:
  Example: {Endpoint: https://service.test/example}
""")
    graph = analyze_project(tmp_path, None)
    assert not any(e["kind"] in {"APP_HTTP", "SERVICE_DNS"} for e in graph["edges"])
    assert not any(n["type"] == "CI::Code::Config" for n in graph["nodes"].values())


def test_cloudformation_json_does_not_hide_normal_json_configuration(tmp_path):
    path = tmp_path / "app.json"
    config = {"Resources": {"web": {"Endpoint": "https://service.test"}}}
    assert len(list(extract(path, json.dumps(config)))) == 1
    config["Resources"]["web"]["Type"] = "Custom::Web"
    assert not list(extract(path, json.dumps(config)))
