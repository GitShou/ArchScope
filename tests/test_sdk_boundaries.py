"""All frontends must bind the same SDK operation to its source and environment."""

import pytest

from archscope.python_ops import calls


@pytest.mark.parametrize(
    "suffix,code,operation,wrong_client",
    [
        (
            "py",
            """import boto3, os
def handler():
    c = boto3.client('s3')
    return c.get_object(Bucket=os.environ['SOURCE'])
""",
            "'s3'",
            "'sqs'",
        ),
        (
            "js",
            """import { S3Client, GetObjectCommand } from '@aws-sdk/client-s3';
export function handler() {
    const c = new S3Client({});
    return c.send(new GetObjectCommand({ Bucket: process.env.SOURCE }));
}""",
            "new S3Client",
            "new SQSClient",
        ),
        (
            "php",
            r"""<?php
function handler() {
    $c = new \Aws\S3\S3Client([]);
    return $c->getObject(['Bucket' => $_ENV['SOURCE']]);
}""",
            r"\Aws\S3\S3Client",
            r"\Aws\Sqs\SqsClient",
        ),
    ],
)
def test_source_evidence_and_wrong_service(tmp_path, suffix, code, operation, wrong_client):
    path = tmp_path / f"app.{suffix}"
    path.write_text(code)
    assert list(calls(tmp_path, "app.handler")) == [
        (
            "SOURCE",
            ("s3", "GetObject", "Bucket", "AWS::S3::Bucket", "read"),
            {"file": path.name, "handler_line": 2, "operation_line": 4},
        )
    ]
    path.write_text(code.replace(operation, wrong_client))
    assert not list(calls(tmp_path, "app.handler"))
    path.write_text(code.replace("Bucket", "NotBucket"))
    assert not list(calls(tmp_path, "app.handler"))
