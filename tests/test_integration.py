"""No build, command, provider or unredacted application settings."""

import json
from unittest.mock import Mock

import pytest

from archscope.analysis import analyze_project


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    monkeypatch.setattr("boto3.Session", Mock(side_effect=AssertionError("AWS")))


def project(base, **repos):
    rows = []
    for repo, files in repos.items():
        rows.append({"id": repo, "path": repo})
        for name, text in files.items():
            file = base / repo / name
            file.parent.mkdir(exist_ok=True, parents=True)
            file.write_text(text, encoding="utf8")
    cfg = base / "project.json"
    cfg.write_text(json.dumps({"repositories": rows}))
    data = analyze_project(base, cfg)
    serialized = json.dumps(data)
    assert all(t not in serialized for t in ("PRIVATE_VALUE", "private.example.org", "_app_hints"))
    for edge in relations(data):
        sites = edge["evidence_sites"]
        assert sites[0]["node"] == edge["source_id"]
        assert sites[-1]["node"] == edge["target_id"]
        assert edge["status"] == "conditional"
        assert all((base / site["template"]).is_file() for site in sites)
    return data


def relations(graph):
    return [edge for edge in graph["edges"] if edge["kind"].startswith("APP_")]


def test_deployment_and_environment_require_a_unique_handler(tmp_path):
    infra = {
        "main.yml": """Resources:
  Storage: {Type: 'AWS::RDS::DBInstance'}
  Function:
    Type: AWS::Lambda::Function
    Properties:
      Handler: task.handler
      Environment:
        Variables:
          DB_HOST: !GetAtt Storage.Endpoint.Address
          API_KEY: PRIVATE_VALUE
"""
    }
    source = {
        "task.py": """import os
def handler():
    return os.getenv('DB_HOST')
"""
    }
    g = project(tmp_path, infra=infra, web=source)
    assert sorted(e["kind"] for e in relations(g)) == ["APP_DATABASE", "APP_DEPLOYMENT", "APP_ENV"]
    edge = next(e for e in relations(g) if e["kind"] == "APP_DATABASE")
    assert [s["line"] for s in edge["evidence_sites"]] == [3, 9, 2]
    assert "application" in g["metadata"]["repository_roles"]["web"]
    assert "infrastructure" in g["metadata"]["repository_roles"]["infra"]
    ambiguous = project(tmp_path, infra=infra, web=source, worker=source)
    assert not relations(ambiguous)


@pytest.mark.parametrize(
    "framework,script,file,body",
    [
        (
            "WordPress",
            "wp core download --version=latest",
            "wp-includes/class-wpdb.php",
            "<?php class wpdb { function connect(){ mysqli_connect($server); } }",
        ),
        (
            "Moodle",
            "wget -O /tmp/moodle.tgz ${MoodleDirectDownloadURL}\n                tar -xvzf /tmp/moodle.tgz -C /tmp/moodle/",
            "lib/dml/mysqli_native_moodle_database.php",
            "<?php class mysqli_native_moodle_database extends moodle_database {}",
        ),
    ],
)
def test_framework_from_active_init_has_two_sources(tmp_path, framework, script, file, body):
    template = (
        """Resources:
  Host:
    Type: AWS::EC2::Instance
    Properties:
      UserData: {Fn::Base64: 'cfn-init --resource Host'}
    Metadata:
      AWS::CloudFormation::Init:
        config:
          commands:
            install:
              command: |
                """
        + script
    )
    app = {file: body}
    g = project(tmp_path, infra={"main.yml": template}, web=app)
    (edge,) = relations(g)
    assert edge["kind"] == "APP_DEPLOYMENT"
    assert g["nodes"][edge["source_id"]]["framework"] == framework
    assert not relations(project(tmp_path, infra={"main.yml": template}, web=app, other=app))
    assert not relations(
        project(tmp_path, infra={"main.yml": template.replace("cfn-init", "echo")}, web=app)
    )


def test_git_clone_maps_only_a_matching_application_repository(tmp_path):
    template = """Resources:
  Host:
    Type: AWS::EC2::Instance
    Properties:
      UserData:
        Fn::Base64: |
          # git clone https://private.example.org/other.git
          git clone https://private.example.org/order.git /opt/app
"""
    app = {
        "app.py": "import requests\nrequests.get('https://private.example.org/api?key=PRIVATE_VALUE')"
    }
    g = project(tmp_path, infra={"main.yml": template}, order=app, other=app)
    (edge,) = relations(g)
    assert edge["kind"] == "APP_DEPLOYMENT"
    assert g["nodes"][edge["source_id"]]["repository"] == "order"


def test_container_build_tag_not_base_image(tmp_path):
    infra = {
        "main.yml": """Resources:
  Task:
    Type: AWS::ECS::TaskDefinition
    Properties:
      ContainerDefinitions:
        - {Name: shop, Image: 'registry.example.org/order:prod'}
"""
    }
    source = {
        "Dockerfile": "FROM python:3 AS base\nFROM base\n",
        "build.sh": "docker build -t registry.example.org/order:prod .",
    }
    g = project(tmp_path, infra=infra, web=source)
    (edge,) = relations(g)
    assert g["nodes"][edge["source_id"]]["source"]["line"] == 2
    assert any(site["template"] == "web/build.sh" for site in edge["evidence_sites"])
    source["build.sh"] = "docker build -t registry.example.org/order:test ."
    assert not relations(project(tmp_path, infra=infra, web=source))


def test_alias_links_and_wrappers_require_structural_evidence(tmp_path):
    infra = {
        "app.yml": """Resources:
  DB: {Type: 'AWS::RDS::DBCluster'}
  ALB: {Type: 'AWS::ElasticLoadBalancingV2::LoadBalancer'}
  Host:
    Type: AWS::Route53::RecordSet
    Properties: {Name: db.test, Type: CNAME, ResourceRecords: [!GetAtt DB.Endpoint.Address]}
  Site:
    Type: AWS::Route53::RecordSet
    Properties: {Name: api.test, Type: A, AliasTarget: {DNSName: !GetAtt ALB.DNSName}}
"""
    }
    lib = {
        "client.py": "import requests\ndef orders():\n    return requests.get('https://api.test/p?key=PRIVATE_VALUE')"
    }
    web = {
        "main.py": "from client import orders as get_orders\nget_orders()",
        "config.php": "<?php define('DB_HOST', 'db.test');",
    }
    g = project(tmp_path, infra=infra, web=web, shared=lib)
    assert sorted(e["kind"] for e in relations(g)) == ["APP_DATABASE", "APP_HTTP", "APP_WRAPPER"]
    assert "library" in g["metadata"]["repository_roles"]["shared"]
    web["main.py"] = "from client import orders as get_orders\nget_orders=other\nget_orders()"
    assert not any(
        e["kind"] == "APP_WRAPPER"
        for e in relations(project(tmp_path, infra=infra, web=web, shared=lib))
    )


def test_http_api_mapping_follows_a_single_domain_target(tmp_path):
    infra = {
        "main.yml": """Resources:
  Gateway: {Type: 'AWS::ApiGateway::RestApi'}
  Host:
    Type: AWS::ApiGateway::DomainName
    Properties: {DomainName: api.test}
  Route:
    Type: AWS::ApiGateway::BasePathMapping
    Properties: {DomainName: !Ref Host, RestApiId: !Ref Gateway}
"""
    }
    web = {"order.js": 'fetch("https://api.test/v1/order?key=PRIVATE_VALUE")'}
    g = project(tmp_path, infra=infra, web=web)
    (edge,) = relations(g)
    assert edge["kind"] == "APP_HTTP"
    assert [g["nodes"][s["node"]]["logical_id"] for s in edge["evidence_sites"][1:]] == [
        "Host",
        "Route",
        "Gateway",
    ]
    infra["main.yml"] += """  Other: {Type: 'AWS::ApiGateway::RestApi'}
  Version2:
    Type: AWS::ApiGateway::BasePathMapping
    Properties: {DomainName: !Ref Host, RestApiId: !Ref Other, BasePath: v2}
"""
    assert not relations(project(tmp_path, infra=infra, web=web))


def test_wrapper_scope_excludes_shadowed_calls_and_fake_clients(tmp_path):
    lib = {"client.py": "import requests\ndef orders():\n    return requests.get(url)"}
    web = {"main.py": "from client import orders as fetch\ndef handler(fetch):\n    return fetch()"}
    assert not relations(project(tmp_path, web=web, shared=lib))
    lib["client.py"] = "import requests\ndef orders(requests):\n    return requests.get(url)"
    web["main.py"] = "from client import orders as fetch\nfetch()"
    assert not relations(project(tmp_path, web=web, shared=lib))


def test_mixed_repository_keeps_handler_and_env_scope(tmp_path):
    infra = {
        "main.yml": """Resources:
  Storage: {Type: 'AWS::RDS::DBInstance'}
  Function:
    Type: AWS::Lambda::Function
    Properties:
      Handler: task.handler
      Environment:
        Variables: {DB_HOST: !GetAtt Storage.Endpoint.Address, DB_PASSWORD: PRIVATE_VALUE}
"""
    }
    web = {
        "site.yml": "Resources: {Assets: {Type: 'AWS::S3::Bucket'}}",
        "task.py": """import os
def handler():
    return os.getenv('DB_PASSWORD')
def unrelated():
    return os.getenv('DB_HOST')
""",
    }
    (deployment,) = relations(project(tmp_path, infra=infra, web=web))
    assert deployment["kind"] == "APP_DEPLOYMENT"
    web["task.py"] = "import os\ndef handler():\n    return os.environ['DB_HOST']"
    g = project(tmp_path, infra=infra, web=web)
    assert sorted(e["kind"] for e in relations(g)) == ["APP_DATABASE", "APP_DEPLOYMENT", "APP_ENV"]
    assert g["metadata"]["repository_roles"]["web"] == ["application", "infrastructure"]
    other = {"task.py": web["task.py"]}
    assert not relations(project(tmp_path, infra=infra, web=web, other=other))


def test_runtime_and_custom_handler(tmp_path):
    infra = {
        "main.yml": """Resources:
  Worker:
    Type: AWS::Lambda::Function
    Properties: {Handler: task.handler, Runtime: python3.12}
"""
    }
    js = {"task.js": "export function handler(){ return process.env.DB_HOST; }"}
    assert not relations(project(tmp_path, infra=infra, web=js))
    infra["main.yml"] = infra["main.yml"].replace("task.handler", "task.run")
    py = {"task.py": "def run(event, context):\n    return 3"}
    g = project(tmp_path, infra=infra, app=py)
    assert not g["metadata"]["partial"]
    assert [e["kind"] for e in relations(g)] == ["APP_DEPLOYMENT"]


@pytest.mark.parametrize(
    "handler", ["export function run(){return VALUE;}", "exports.run = () => VALUE;"]
)
def test_node_runtime_limits_environment_to_the_exported_handler(tmp_path, handler):
    infra = {
        "main.yml": """Resources:
  Data:
    Type: AWS::RDS::DBCluster
  Worker:
    Type: AWS::Lambda::Function
    Properties:
      Handler: task.run
      Runtime: nodejs22.x
      Environment:
        Variables: {DB_HOST: !GetAtt Data.Endpoint.Address}
"""
    }
    suffix = "\nfunction unrelated(){return process.env.DB_HOST;}"
    web = {"task.js": handler.replace("VALUE", "3") + suffix}
    assert [e["kind"] for e in relations(project(tmp_path, infra=infra, web=web))] == [
        "APP_DEPLOYMENT"
    ]
    web["task.js"] = handler.replace("VALUE", "process.env.DB_HOST") + suffix
    g = project(tmp_path, infra=infra, web=web)
    assert sorted(e["kind"] for e in relations(g)) == ["APP_DATABASE", "APP_DEPLOYMENT", "APP_ENV"]
    assert all(e["evidence_sites"][0]["line"] == 1 for e in relations(g))


def test_single_repo_infra_and_handler(tmp_path):
    (tmp_path / "main.yml").write_text("""Resources:
  Worker:
    Type: AWS::Lambda::Function
    Properties: {Handler: task.handler, Runtime: python3.12}
""")
    (tmp_path / "task.py").write_text("def handler(event, context):\n    return 3")
    assert [e["kind"] for e in relations(analyze_project(tmp_path, None))] == ["APP_DEPLOYMENT"]


def test_terraform_collection_endpoint(tmp_path):
    infra = {
        "main.tf": """resource "aws_opensearchserverless_collection" "products" {}
resource "aws_lambda_function" "search" {
  handler = "task.run"
  runtime = "python3.12"
  environment {
    variables = { SEARCH_URL = aws_opensearchserverless_collection.products.collection_endpoint }
  }
}
"""
    }
    app = {"task.py": "import os\ndef run():\n    return os.environ.get('SEARCH_URL')"}
    g = project(tmp_path, infra=infra, app=app)
    (edge,) = [e for e in relations(g) if e["kind"] == "APP_HTTP"]
    assert g["nodes"][edge["target_id"]]["type"] == "AWS::OpenSearchServerless::Collection"


@pytest.mark.parametrize(
    "service,attribute",
    [
        ("AWS::OpenSearchService::Domain", "DomainEndpoint"),
        ("AWS::OpenSearchServerless::Collection", "CollectionEndpoint"),
    ],
)
def test_opensearch_endpoint_requires_an_address_attribute(tmp_path, service, attribute):
    template = f"""Resources:
  Search:
    Type: {service}
  Worker:
    Type: AWS::Lambda::Function
    Properties:
      Handler: task.run
      Runtime: python3.12
      Environment:
        Variables:
          SEARCH_URL: !GetAtt Search.{attribute}
"""
    app = {"task.py": "import os\ndef run():\n    return os.getenv('SEARCH_URL')"}
    g = project(tmp_path, infra={"main.yml": template}, app=app)
    (edge,) = [e for e in relations(g) if e["kind"] == "APP_HTTP"]
    assert g["nodes"][edge["target_id"]]["type"] == service
    bare = template.replace(f"!GetAtt Search.{attribute}", "!Ref Search")
    g = project(tmp_path, infra={"main.yml": bare}, app=app)
    assert not any(e["kind"] == "APP_HTTP" for e in relations(g))


def test_git_clone_keeps_one_deployment_per_repository(tmp_path):
    infra = {
        "main.yml": """Resources:
  Web:
    Type: AWS::EC2::Instance
    Properties: {UserData: 'git clone https://private.example.org/shop.git /opt/shop'}
"""
    }
    source = "import requests\nrequests.get('https://private.example.org/store')"
    web = {"cart.py": source, "index.py": source}
    (edge,) = relations(project(tmp_path, infra=infra, shop=web))
    assert edge["kind"] == "APP_DEPLOYMENT"
    assert edge["evidence_sites"][0]["template"] == "shop/cart.py"


def test_nonroot_api_mapping_without_path_evidence_is_not_linked(tmp_path):
    infra = {
        "main.yml": """Resources:
  Gateway: {Type: 'AWS::ApiGatewayV2::Api'}
  Host:
    Type: AWS::ApiGatewayV2::DomainName
    Properties: {DomainName: api.test}
  Route:
    Type: AWS::ApiGatewayV2::ApiMapping
    Properties: {DomainName: !Ref Host, ApiId: !Ref Gateway, ApiMappingKey: api}
"""
    }
    web = {"index.js": "fetch('https://api.test/unrelated')"}
    assert not relations(project(tmp_path, infra=infra, web=web))


@pytest.mark.parametrize(
    "command, count", [("./deploy.sh", 1), ("echo ./deploy.sh", 0), ("./absent.sh", 0)]
)
def test_init_follows_selected_commands_and_invoked_script_files(tmp_path, command, count):
    template = """Resources:
  Web:
    Type: AWS::EC2::Instance
    Properties:
      UserData: /opt/aws/bin/cfn-init --configsets deploy --resource Web
    Metadata:
      AWS::CloudFormation::Init:
        configSets: {deploy: [build, install]}
        build:
          files:
            /tmp/readme.txt: {content: 'wp core download'}
            /tmp/deploy.sh: {content: !Join ['', ['wp core ', 'download']]}
        install:
          commands:
            launch:
              cwd: /tmp
              command: COMMAND
        other:
          commands: {inactive: {command: 'wp core download'}}
""".replace("COMMAND", command)
    app = {"wp-includes/class-wpdb.php": "<?php class wpdb {}"}
    g = project(tmp_path, infra={"main.yml": template}, web=app)
    assert len(relations(g)) == count
    if count:
        assert relations(g)[0]["evidence_sites"][-1]["line"] == 12
    wrong = template.replace("--resource Web", "--resource Other")
    assert not relations(project(tmp_path, infra={"main.yml": wrong}, web=app))


def test_empty_function_does_not_create_an_application_candidate(tmp_path):
    g = project(
        tmp_path,
        infra={
            "main.tf": """resource "aws_lambda_function" "job" {
            count = length([])
            runtime = "python3.12"
            handler = "task.handler"
        }"""
        },
        app={"task.py": "def handler(): return 3"},
    )
    assert not relations(g)
