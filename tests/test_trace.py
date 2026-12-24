import pytest

from archscope.python_ops import calls


@pytest.mark.parametrize(
    "change",
    [
        "upload = lambda: None",
        "handler = lambda: None",
        "boto3 = fake_client",
        "os = fake_environment",
        "def upload():\n    return None",
        "from other import upload",
        "if flag:\n    upload = replacement",
        "del upload",
    ],
)
def test_ambiguous_python_binding(tmp_path, change):
    path = tmp_path / "app.py"
    source = """import boto3, os
def handler(event, context):
    return upload()
def upload():
    client = boto3.client("s3")
    client.put_object(Bucket=os.environ["BUCKET"])
"""
    path.write_text(source)
    (hit,) = calls(tmp_path, "app.handler")
    assert hit[0] == "BUCKET"
    assert hit[2] == {"file": "app.py", "handler_line": 2, "operation_line": 6}
    path.write_text(source + change)
    assert not list(calls(tmp_path, "app.handler"))


@pytest.mark.parametrize("arg", ["upload", "*, upload", "*upload", "**upload", "upload, /"])
def test_local_parameter_shadows_helper(tmp_path, arg):
    (tmp_path / "app.py").write_text(f"""import boto3, os
def handler({arg}):
    return upload()
def upload():
    client = boto3.client("s3")
    client.put_object(Bucket=os.environ["BUCKET"])
""")
    assert not list(calls(tmp_path, "app.handler"))


def test_local_assignment_expression_shadows_import(tmp_path):
    (tmp_path / "layer.py").write_text("""import os, boto3
def upload():
    c = boto3.client("s3")
    c.put_object(Bucket=os.environ["DEST"])
""")
    (tmp_path / "app.py").write_text("""from layer import upload
def handler():
    (upload := lambda: None)
    return upload()
""")
    assert not list(calls(tmp_path, "app.handler"))


@pytest.mark.parametrize("override", ["    upload = lambda self: None", "    del upload"])
def test_method_rebound_in_class_body(tmp_path, override):
    (tmp_path / "app.py").write_text(f"""import os, boto3
class Store:
    def upload(self):
        c = boto3.client("s3")
        c.put_object(Bucket=os.environ["DEST"])
{override}
def handler():
    store = Store()
    return store.upload()
""")
    assert not list(calls(tmp_path, "app.handler"))


def test_rebound_client_does_not_keep_the_old_service(tmp_path):
    (tmp_path / "app.py").write_text("""import os, boto3
def handler():
    client = boto3.client("s3")
    client.put_object(Bucket=os.environ["FIRST"])
    (client := other_client())
    client.put_object(Bucket=os.environ["SECOND"])
""")
    (hit,) = calls(tmp_path, "app.handler")
    assert hit[0] == "FIRST"


def test_comprehension_binding_is_scoped_to_iteration(tmp_path):
    (tmp_path / "app.py").write_text("""import os, boto3
def upload():
    c = boto3.client("s3")
    c.put_object(Bucket=os.environ["DEST"])
items = [upload for upload in [1, 2]]
def handler():
    other = [upload for upload in [3, 4]]
    return upload()
""")
    (hit,) = calls(tmp_path, "app.handler")
    assert hit[0] == "DEST"


def test_helpers(tmp_path):
    main = tmp_path / "main.py"
    main.write_text("from layer import go as run\ndef handle(event):\n return run()")
    (tmp_path / "layer.py").write_text("import db as store\ndef go():\n return store.save()")
    (tmp_path / "db.py").write_text("""import os, boto3, layer
raise RuntimeError("must not execute")
def save():
    c=boto3.client("dynamodb")
    c.put_item(TableName=os.environ["TABLE"])
    layer.go()
""")
    (hit,) = calls(tmp_path, "main.handle")
    assert hit[0] == "TABLE" and hit[2] == {"file": "db.py", "handler_line": 2, "operation_line": 5}
    main.write_text("from layer import go as run\ndef handle(run):\n return run()")
    assert not list(calls(tmp_path, "main.handle"))


def test_inherited_wrapper(tmp_path):
    path = tmp_path / "app.py"
    path.write_text("""import os,boto3
class Base:
    def save(self):
        return self.write()
    def write(self):
        client=boto3.client("s3")
        client.put_object(Bucket=os.environ["DEST"])
class Store(Base):
    pass
def handler(event,ctx):
    db=Store()
    return db.save()
""")
    (hit,) = calls(tmp_path, "app.handler")
    assert hit[1][1] == "PutObject"
    path.write_text(path.read_text().replace("    pass", "    def write(self): pass"))
    assert not list(calls(tmp_path, "app.handler"))
