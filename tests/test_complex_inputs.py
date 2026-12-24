"""Acceptance tests for incomplete OpenAPI and cross-environment wrapper calls."""

from archscope.server_analysis import analyze


def test_partial_openapi_keeps_other_specs_without_source_text():
    data = analyze(
        {
            "bad.yaml": 'openapi: 3.0.0\npaths: {}\nprivate: "do-not-report-\\d"',
            "good.yaml": "openapi: 3.0.0\npaths:\n  /orders:\n    get: {}",
        }
    )
    assert data["errors"] == ["bad.yaml"]
    assert [s["path"] for s in data["specs"]] == ["/orders"]
    assert "3行目" in data["issues"][0]["reason"]
    assert "do-not-report" not in str(data)


def test_same_named_s3_wrappers_stay_in_their_environment():
    files = {}
    for env in ("prod", "test"):
        files[env + "/app.js"] = """const express=require("express"), app=express();
const {download}=require("./lib");
app.get("/orders", (req,res)=>download());
app.listen(3000);"""
        files[env + "/lib.js"] = (
            """const AWS=require("aws-sdk"), s3=new AWS.S3();
exports.download=()=>s3.getObject({Bucket:'orders-"""
            + env
            + """'}).promise();"""
        )
    routes = analyze(files)["routes"]
    assert len(routes) == 2
    for route in routes:
        env = route["file"].split("/")[0]
        assert [(s["operation"], s["target"]) for s in route["steps"] if s["kind"] == "sdk"] == [
            ("GetObject", "orders-" + env)
        ]
