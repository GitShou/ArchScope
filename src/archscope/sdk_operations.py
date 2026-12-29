"""Operations supported by the local SDK recognizers in all languages."""

OPS = {
    "get_item": ("dynamodb", "GetItem", "TableName", "AWS::DynamoDB::Table", "read"),
    "put_item": ("dynamodb", "PutItem", "TableName", "AWS::DynamoDB::Table", "write"),
    "get_object": ("s3", "GetObject", "Bucket", "AWS::S3::Bucket", "read"),
    "put_object": ("s3", "PutObject", "Bucket", "AWS::S3::Bucket", "write"),
    "send_message": ("sqs", "SendMessage", "QueueUrl", "AWS::SQS::Queue", "publish"),
}
