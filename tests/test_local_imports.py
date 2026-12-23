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
