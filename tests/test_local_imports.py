import pytest

from archscope.python_ops import calls


@pytest.mark.parametrize("ext", ["ts", "js"])
def test_relative(tmp_path, ext):
    (tmp_path / "lib").mkdir()
    main = tmp_path / ("main." + ext)
    main.write_text("import {save as go} from './lib/api'; export function handler(){return go();}")
    helper = tmp_path / "lib" / ("api." + ext)
    helper.write_text("""import {S3Client,PutObjectCommand} from '@aws-sdk/client-s3';
const c=new S3Client({});
export function save(){return c.send(new PutObjectCommand({Bucket:process.env.DEST}));}
""")
    (hit,) = calls(tmp_path, "main.handler")
    assert hit[2]["file"] == "lib/api." + ext and hit[2]["operation_line"] == 3
    main.write_text(main.read_text().replace("handler()", "handler(go)"))
    assert not list(calls(tmp_path, "main.handler"))


def test_php_require(tmp_path):
    main = tmp_path / "main.php"
    main.write_text("<?php require_once __DIR__ . '/db.php'; function handler(){return save();}")
    (tmp_path / "db.php").write_text(r"""<?php
use Aws\S3\S3Client;
function save(){ $c=new S3Client([]);return $c->putObject(['Bucket'=>getenv('DEST')]);}
""")
    (hit,) = calls(tmp_path, "main.handler")
    assert hit[2]["file"] == "db.php"
    main.write_text("<?php require_once $path; function handler(){return save();}")
    assert not list(calls(tmp_path, "main.handler"))


@pytest.mark.parametrize(
    "ext,folder", [("js", "node_modules"), ("php", "diagram-output"), ("ts", "lib")]
)
def test_import_candidates_must_be_covered_by_job_cache(tmp_path, ext, folder):
    from collections import OrderedDict
    from types import SimpleNamespace

    from archscope.analysis import analyze_project
    from archscope.jobs import current

    (tmp_path / "root.yaml").write_text("""Resources:
  Store: {Type: 'AWS::S3::Bucket'}
  App:
    Type: AWS::Lambda::Function
    Properties:
      Handler: main.handler
      Environment: {Variables: {DEST: !Ref Store}}
""")
    if ext == "php":
        entry = f"<?php require_once __DIR__ . '/{folder}/api.php'; function handler(){{return save();}}"
        source = r"""<?php
use Aws\S3\S3Client;
function save(){ $c=new S3Client([]);return $c->putObject(['Bucket'=>getenv('DEST')]);}
"""
    else:
        entry = (
            f"import {{save}} from './{folder}/api'; export function handler(){{return save();}}"
        )
        source = """import {S3Client,PutObjectCommand} from '@aws-sdk/client-s3';
const c=new S3Client({});
export function save(){return c.send(new PutObjectCommand({Bucket:process.env.DEST}));}
"""
    (tmp_path / f"main.{ext}").write_text(entry)
    helper = tmp_path / folder / f"api.{ext}"
    state = {"reused": 0, "analysed": 0}
    token = current.set((state, OrderedDict(), SimpleNamespace(check=lambda: None)))
    try:
        assert not analyze_project(tmp_path, None)["code_operations"]
        helper.parent.mkdir()
        helper.write_text(source)
        for _ in range(2):
            (hit,) = analyze_project(tmp_path, None)["code_operations"]
            assert hit["operation"] == "PutObject"
        helper.write_text(
            source.replace("putObject", "getObject").replace("PutObject", "GetObject")
        )
        (hit,) = analyze_project(tmp_path, None)["code_operations"]
        assert hit["operation"] == "GetObject"
        assert state["reused"] == int(folder == "lib")
    finally:
        current.reset(token)
