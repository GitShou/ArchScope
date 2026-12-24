"""Non-executable benchmark fixture. Inspect syntax only."""

import os

import boto3


def handler(event, context):
    client = boto3.client("dynamodb")
    client.put_item(TableName=os.environ["TABLE"], Item={})
    client.get_item(TableName=context.table, Key={})
    context.storage.get_object(Bucket=context.bucket, Key=context.key)
    context.archive.put_object(Bucket=context.local, Key=context.key)
    context.queue.send_message(**context.queue_request)
