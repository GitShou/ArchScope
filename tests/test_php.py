import pytest

from archscope.php_ops import CLIENTS
from archscope.python_ops import OPS, calls


@pytest.mark.parametrize("op", OPS.values())
def test_php(tmp_path, op):
    klass = next(k for k, v in CLIENTS.items() if v == op[0])
    code = f"""<?php
use {klass} as Storage;
function handler() {{ return save(); }}
function save() {{
  $sdk=new Storage([]);
  $dest=getenv('DEST');
  $args=['{op[2]}'=>$dest];
  return $sdk->{op[1]}($args);
}}
"""
    path = tmp_path / "index.php"
    path.write_text(code)
    found = list(calls(tmp_path, "index.handler"))
    assert len(found) == 1 and found[0][:2] == ("DEST", op)
    assert found[0][2]["operation_line"] == 8
    for bad in [
        code.replace(klass, "Fake"),
        code.replace("return $sdk", "$sdk=null;return $sdk"),
        code.replace("getenv", "other"),
        code.replace("return save();", "return;save();"),
    ]:
        path.write_text(bad)
        assert not list(calls(tmp_path, "index.handler"))


def test_closure(tmp_path):
    (tmp_path / "index.php").write_text(r"""<?php
return function($event) {
 $c=new \Aws\S3\S3Client([]);
 return $c->getObject(['Bucket'=>$_ENV['DATA']]);
};""")
    assert next(iter(calls(tmp_path, "index.php")))[:2] == ("DATA", OPS["get_object"])
