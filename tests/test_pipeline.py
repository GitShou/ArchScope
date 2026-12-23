import pytest

from archscope.cli import analyze_project


@pytest.mark.parametrize("ext", ["js", "ts", "py"])
@pytest.mark.parametrize(
    "method,service,client,command,field,kind",
    [
        ("get_item", "dynamodb", "DynamoDB", "GetItem", "TableName", "DynamoDB::Table"),
        ("put_item", "dynamodb", "DynamoDB", "PutItem", "TableName", "DynamoDB::Table"),
        ("get_object", "s3", "S3", "GetObject", "Bucket", "S3::Bucket"),
        ("put_object", "s3", "S3", "PutObject", "Bucket", "S3::Bucket"),
        ("send_message", "sqs", "SQS", "SendMessage", "QueueUrl", "SQS::Queue"),
    ],
)
def test_end_to_end(tmp_path, ext, method, service, client, command, field, kind):
    cfg = tmp_path / "cfg.yaml"
    cfg.write_text("roots: [{id: app, kind: cfn, path: app.yml}]")
    (tmp_path / "app.yml").write_text(f"""Resources:
  Store:
    Type: AWS::{kind}
  Handler:
    Type: AWS::Lambda::Function
    Properties:
      Handler: index.handler
      Environment:
        Variables:
          TARGET: !Ref Store
""")
    source = tmp_path / ("index." + ext)
    if ext == "py":
        source.write_text(f"""import os
import boto3
def handler(event,context):
    client=boto3.client('{service}')
    return client.{method}({field}=os.environ['TARGET'])
""")
    else:
        source.write_text(f"""import {{ {client}Client, {command}Command }} from '@aws-sdk/client-{service}';
const client = new {client}Client({{}});
export const handler = async () => {{
  await client.send(new {command}Command({{ {field}: process.env.TARGET }}));
}};
""")
    result = analyze_project(tmp_path, cfg)
    [op] = result["code_operations"]
    assert op["operation"] == command
    assert op["to"].endswith("#Store")
    source.write_text(source.read_text().replace("TARGET", "OTHER"))
    assert analyze_project(tmp_path, cfg)["code_operations"] == []
