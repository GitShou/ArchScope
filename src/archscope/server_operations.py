"""Recognize Node client operations. Never return query text, credentials or connection strings."""

import re

from .server_symbols import UNKNOWN, Value, arguments, field, object_property, property_name, text
from .table_access import cli_queries, pg_table

# package name -> service, resource argument, v2/v3 operation names
_SERVICES = {
    "s3": (
        "S3",
        "Bucket",
        "GetObject PutObject DeleteObject DeleteObjects HeadObject ListObjects ListObjectsV2 HeadBucket CreateMultipartUpload UploadPart CompleteMultipartUpload CopyObject Upload",
    ),
    "dynamodb": (
        "DynamoDB",
        "TableName",
        "GetItem PutItem UpdateItem DeleteItem Query Scan DescribeTable",
    ),
    "sqs": (
        "SQS",
        "QueueUrl",
        "SendMessage ReceiveMessage DeleteMessage SendMessageBatch GetQueueAttributes PurgeQueue",
    ),
    "sns": ("SNS", "TopicArn", "Publish PublishBatch Subscribe"),
    "lambda": ("Lambda", "FunctionName", "Invoke InvokeAsync GetFunction"),
    "ssm": ("SSM", "Name", "GetParameter PutParameter DeleteParameter"),
    "secrets-manager": (
        "SecretsManager",
        "SecretId",
        "GetSecretValue PutSecretValue DescribeSecret",
    ),
    "eventbridge": ("EventBridge", "EventBusName", "PutEvents"),
    "kinesis": ("Kinesis", "StreamName", "PutRecord PutRecords DescribeStream"),
    "sfn": ("SFN", "stateMachineArn", "StartExecution StartSyncExecution"),
}
_CLASSES = {service: key for key, (service, _, _) in _SERVICES.items()}
_DOCUMENT = {
    "Get": "GetItem",
    "Put": "PutItem",
    "Delete": "DeleteItem",
    "Update": "UpdateItem",
    "Query": "Query",
    "Scan": "Scan",
}
_MONGO = {
    "find",
    "findOne",
    "aggregate",
    "countDocuments",
    "insertOne",
    "insertMany",
    "replaceOne",
    "updateOne",
    "updateMany",
    "deleteOne",
    "deleteMany",
    "findOneAndUpdate",
    "findOneAndDelete",
    "findOneAndReplace",
    "bulkWrite",
    "distinct",
}
_REDIS = {
    "get",
    "set",
    "del",
    "exists",
    "mget",
    "mset",
    "getdel",
    "setex",
    "psetex",
    "setnx",
    "expire",
    "ttl",
    "incr",
    "incrby",
    "decr",
    "decrby",
    "hget",
    "hset",
    "hdel",
    "hgetall",
    "hmget",
    "hmset",
    "zadd",
    "zrange",
    "zrem",
    "lpush",
    "lrange",
    "lpop",
    "rpush",
    "rpop",
    "sadd",
    "srem",
    "smembers",
    "publish",
    "subscribe",
    "unlink",
    "scan",
    "keys",
}
_ENV = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,127}")
_IDENTIFIER = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9._-]{0,127}")
_SENSITIVE = re.compile(r"(?i)(?:AKIA|ASIA)[A-Z0-9]{16}|[a-f0-9]{32,}|eyJ[\w-]{16,}\.")


def environment(value):
    return (
        value.name
        if value.kind == "env" and _ENV.fullmatch(value.name) and not _SENSITIVE.search(value.name)
        else ""
    )


def _connection_env(module, node, depth=0):
    if not node or depth > 12:
        return ""
    if node.type == "binary_expression" and text(field(node, "operator")) in {"||", "??"}:
        if module.value(field(node, "right"), depth).kind != "literal":
            return ""
        return _connection_env(module, field(node, "left"), depth + 1)
    if node.type == "array":
        children = [child for child in node.named_children if child.type != "comment"]
        return _connection_env(module, children[0], depth + 1) if len(children) == 1 else ""
    value = module.value(node, depth)
    if value.kind == "object" and value.node.id not in value.module.modified:
        for key in ("connectionString", "url", "host", "server", "socket", "addresses", "seeds"):
            item = object_property(value.node, key)
            if item:
                return _connection_env(value.module, item, depth + 1)
    return environment(value)


def factory(module, node, fn, obj, method, args, depth):
    first = args[0] if args else None
    if obj.kind == "database":
        if obj.name == "PostgreSQL" and method == "connect":
            return obj
        if obj.name == "MongoDB" and method in {"db", "collection", "connect"}:
            return obj
        if obj.name in {"Redis", "Valkey"} and method in {
            "duplicate",
            "connect",
            "multi",
            "pipeline",
        }:
            return obj
    if fn.kind != "package":
        return UNKNOWN
    package, ctor = fn.name, fn.extra
    if package == "pg" and ctor in {"Pool", "Client"}:
        return Value(
            "database", "PostgreSQL", module=module, node=node, env=_connection_env(module, first)
        )
    if package == "mongodb" and ctor in {"MongoClient", "MongoClient.connect"}:
        return Value("database", "MongoDB", env=_connection_env(module, first))
    if (
        (package in {"redis", "@redis/client"} and ctor in {"createClient", "createCluster"})
        or (package == "ioredis" and ctor in {"", "Redis", "default", "Cluster", "Redis.Cluster"})
        or (
            package in {"@valkey/valkey-glide", "@valkey/valkey-glide-core"}
            and ctor in {"GlideClient.createClient", "GlideClusterClient.createClient"}
        )
        or package == "iovalkey"
        and ctor in {"", "default", "Redis", "Valkey"}
    ):
        service = "Valkey" if "valkey" in package else "Redis"
        return Value("database", service, env=_connection_env(module, first))
    if node.type == "new_expression":
        if package.startswith("aws-sdk/clients/"):
            service = package.removeprefix("aws-sdk/clients/")
            if not ctor and service in _SERVICES:
                return Value("sdk", service, "v2")
            if service == "dynamodb" and ctor == "DocumentClient":
                return Value("sdk", "dynamodb", "document")
        if package == "aws-sdk":
            if ctor == "DynamoDB.DocumentClient":
                return Value("sdk", "dynamodb", "document")
            if ctor in _CLASSES:
                return Value("sdk", _CLASSES[ctor], "v2")
        if package.startswith("@aws-sdk/client-"):
            key = package.removeprefix("@aws-sdk/client-")
            if key in _SERVICES:
                cls, _, allowed = _SERVICES[key]
                if ctor in {cls, cls + "Client"}:
                    return Value("sdk", key, "v3" if ctor.endswith("Client") else "aggregate")
                if ctor.endswith("Command") and ctor[:-7] in allowed.split():
                    return Value("command", key, ctor[:-7], module, first)
        if (
            package == "@aws-sdk/lib-dynamodb"
            and ctor.endswith("Command")
            and ctor[:-7] in _DOCUMENT
        ):
            return Value("document_command", "dynamodb", _DOCUMENT[ctor[:-7]], module, first)
    if package == "@aws-sdk/lib-dynamodb" and ctor == "DynamoDBDocumentClient.from":
        wrapped = module.value(first, depth)
        if wrapped.kind == "sdk" and wrapped.name == "dynamodb" and wrapped.extra == "v3":
            return Value("sdk", "dynamodb", "document_v3")
    return UNKNOWN


def _database(module, client, method, arg):
    service = client.name
    if service == "PostgreSQL" and method == "query":
        sql = module.value(arg)
        if sql.kind == "object":
            sql = module.member(sql, "text")
        match = re.match(
            r"\s*(SELECT|DELETE|UPDATE|INSERT|MERGE|BEGIN|COMMIT|ROLLBACK|CREATE|ALTER|DROP|TRUNCATE)\b",
            sql.name if sql.kind == "literal" else "",
            re.IGNORECASE,
        )
        operation = match[1].upper() if match else "query"
    elif (
        service == "MongoDB"
        and method in _MONGO
        or service in {"Redis", "Valkey"}
        and method.lower() in _REDIS
    ):
        operation = method
    else:
        return
    result = {
        "kind": "database",
        "service": service,
        "operation": operation,
        "label": service + " " + operation,
    }
    if (
        service == "PostgreSQL"
        and sql.kind == "literal"
        and client.node
        and (table := pg_table(sql.name, operation))
    ):
        result["table"] = table
        result["definition"] = {
            "file": client.module.file,
            "line": client.node.start_point.row + 1,
            "column": client.node.start_point.column,
        }
    if client.env:
        result["env"] = client.env
    else:
        result["reason"] = "接続先の環境変数を特定できません"
    return result


def _sdk(module, client, method, arg):
    service, key, allowed = _SERVICES[client.name]
    if method == "send" and client.extra in {"v3", "document_v3", "aggregate"}:
        value = module.value(arg)
        kind = "document_command" if client.extra == "document_v3" else "command"
        if value.kind != kind or value.name != client.name:
            return
        name = value.extra
        options = value.module.value(value.node)
    elif client.extra in {"v2", "aggregate", "document"} and method:
        name = method[:1].upper() + method[1:]
        if client.extra == "document":
            name = _DOCUMENT.get(name, "")
        if name not in allowed.split() or method != method[0].lower() + method[1:]:
            return
        options = module.value(arg)
    else:
        return
    result = {"kind": "sdk", "service": service, "operation": name, "label": service + " " + name}
    destination = module.member(options, key)
    if env := environment(destination):
        result["env"] = env
    elif (
        destination.kind == "literal"
        and _IDENTIFIER.fullmatch(destination.name)
        and not _SENSITIVE.search(destination.name)
        and service not in {"SQS", "SNS", "SFN"}
    ):
        result["target"] = destination.name
    else:
        result["reason"] = "AWS の宛先を特定できません"
    return result


def operation(module, call):
    fn = field(call, "function")
    method = property_name(fn)
    if not method:
        return
    client = module.value(field(fn, "object"))
    if client.kind not in {"database", "sdk"}:
        return
    args = arguments(call)
    arg = args[0] if args else None
    if client.kind == "database":
        result = _database(module, client, method, arg)
        if result and "table" in result:
            if not hasattr(module, "cli_queries"):
                module.cli_queries = cli_queries(module)
            if line := module.cli_queries.get(call.id):
                result["cli_line"] = line
        return result
    return _sdk(module, client, method, arg)
