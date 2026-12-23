import pytest

from archscope.python_ops import OPS, calls


@pytest.mark.parametrize("ext", ["py", "js", "ts"])
@pytest.mark.parametrize("method", list(OPS))
def test_sdk(tmp_path, ext, method):
    service, action, key, _, _ = OPS[method]
    client = {"s3": "S3", "sqs": "SQS", "dynamodb": "DynamoDB"}[service]
    py = f"""import boto3 as aws
import os
def handler(event,ctx):
    return helper()
def helper():
    c=aws.client('{service}')
    return c.{method}({key}=os.environ["DEST"])
"""
    js = f"""import {{ {client}Client as Client, {action}Command as Command }} from '@aws-sdk/client-{service}';
const client = new Client({{}});
export async function handler() {{ return helper(); }}
async function helper() {{
return client.send(new Command({{ {key}: process.env.DEST }}));
}}
"""
    path = tmp_path / f"index.{ext}"
    path.write_text(py if ext == "py" else js)
    rows = list(calls(tmp_path, "index.handler"))
    assert len(rows) == 1
    assert rows[0][:2] == ("DEST", OPS[method])
    path.write_text(
        py.replace("aws.client", "other.client") if ext == "py" else js.replace("@aws-sdk", "other")
    )
    assert not list(calls(tmp_path, "index.handler"))


def test_cycle(tmp_path):
    (tmp_path / "index.py").write_text("def handler(): handler()")
    assert not list(calls(tmp_path, "index.handler"))
