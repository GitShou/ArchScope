"""Parse synthetic text only. No evaluated scripts, network, or live databases."""

import json

from archscope.server_analysis import analyze


def test_mounted_typescript_router_handler_and_order():
    result = analyze(
        {
            "server.ts": """import {createServer} from "node:http";
import app from "./app.js";
createServer(app).listen(Number(process.env.PORT || 3100));""",
            "app.ts": """import express from 'express';
import {api} from './routes';
const app = express();
app.use('/api',api);
export default app;""",
            "routes/index.ts": """import { Router as R } from 'express';
import {get as read} from '../controller';
export const api = R();
api.route('/users/:id').get(read).post(async (req,res)=>res.send('done'));""",
            "controller.ts": """import {lookup} from './db';
export async function get(req:Request,res:Response) {
  if (req.user) return res.json(await lookup());
  else return res.sendStatus(403);
}""",
            "db.ts": """import {Pool as PostgreSQL} from 'pg';
const pool=new PostgreSQL({connectionString:process.env.PG_URI});
export async function lookup(){
 const c=await pool.connect();
 return await c.query('SELECT top_secret FROM persons');
}""",
        }
    )
    assert not result["errors"]
    assert result["listeners"] == [
        {"file": "server.ts", "app": "app.ts", "port": 3100, "env": "PORT", "line": 3}
    ]
    routes = {r["method"]: r for r in result["routes"]}
    assert set(routes) == {"GET", "POST"}
    get = routes["GET"]
    assert (get["entry"], get["port"], get["path"]) == ("server.ts", 3100, "/api/users/:id")
    assert (get["handler"], get["file"], get["line"]) == ("get", "routes/index.ts", 4)
    assert [s["kind"] for s in get["steps"]] == ["handler", "function", "database"]
    step = get["steps"][-1]
    assert (step["file"], step["line"], step["service"], step["operation"], step["env"]) == (
        "db.ts",
        5,
        "PostgreSQL",
        "SELECT",
        "PG_URI",
    )
    assert step["branch"]
    assert "top_secret" not in json.dumps(result)


def test_commonjs_route_aliases_and_both_sdk_versions_without_lambda():
    data = analyze(
        {
            "start.js": """const express=require('express'),app=express();
const routes=require('./http');
app.use('/v1',routes);
app.listen(3000);""",
            "http.js": """const {Router}=require('express');
const r=Router();
const handlers=require('./handlers');
r.get('/blob/:id',handlers.item);
module.exports=r;""",
            "handlers.js": """const AWS=require('aws-sdk');
const storage = new AWS.S3();
const {DynamoDBClient,PutItemCommand:Write}=require('@aws-sdk/client-dynamodb');
const d=new DynamoDBClient();
exports.item=async(req,res)=>{
 const file=await storage.getObject({Bucket:'sample-bucket', Key:'secret-key'}).promise();
 if(file){
 const cmd=new Write({TableName:process.env.TABLE,Item:{ignored:1}});
 await d.send(cmd);
 }else{await storage.deleteObject({Bucket:req.params.destination});}
};""",
        }
    )
    (route,) = data["routes"]
    assert route["path"] == "/v1/blob/:id"
    steps = [s for s in route["steps"] if s["kind"] == "sdk"]
    assert [s["operation"] for s in steps] == ["GetObject", "PutItem", "DeleteObject"]
    assert steps[0]["target"] == "sample-bucket"
    assert steps[1]["env"] == "TABLE"
    assert steps[1]["branch"] != steps[2]["branch"]
    assert steps[2]["reason"] and "target" not in steps[2]
    assert len(data["operations"]) == 3
    assert "secret-key" not in json.dumps(data)


def test_database_drivers_and_chains_without_routes():
    data = analyze(
        {
            "store.ts": """
import { MongoClient } from 'mongodb';
import { createClient } from 'redis';
import Redis from 'ioredis';
import { GlideClient } from '@valkey/valkey-glide';
const mongo = new MongoClient(process.env.MONGO!);
const coll=mongo.db('secret-db').collection('secret-table');
const cache=createClient({url:process.env.REDIS_URL});
const redis=new Redis('redis://admin:credential@secret-host:1234');
const valkey=await GlideClient.createClient({addresses:[{host:process.env.VALKEY_HOST,port:1234}]});
await coll.find({}).toArray();
await coll.insertOne({});
cache.get('private-key');
await redis.set('private-key','private-value');
await valkey.get('private-key');
"""
        }
    )
    assert [(s["service"], s["operation"]) for s in data["operations"]] == [
        ("MongoDB", "find"),
        ("MongoDB", "insertOne"),
        ("Redis", "get"),
        ("Redis", "set"),
        ("Valkey", "get"),
    ]
    assert [s.get("env") for s in data["operations"]] == [
        "MONGO",
        "MONGO",
        "REDIS_URL",
        None,
        "VALKEY_HOST",
    ]
    assert not any(
        s in json.dumps(data) for s in ["secret", "credential", "private", "admin", "redis://"]
    )


def test_openapi_swagger_json_yaml_and_path_safety():
    data = analyze(
        {
            "api.yaml": """openapi: '3.0.0'
servers:
 - url: https://a:b@private.net/v1?key=secret
paths:
  /users/{id}:
    get:
      description: secret
    parameters: []
    patch: {}
""",
            "other.json": json.dumps(
                {"swagger": "2.0", "basePath": "/api", "paths": {"/x": {"post": {}}}}
            ),
            "start.js": """import express from 'express';
const app=express();
app.get('/users/:id?key=secret',()=>{});
app.get(req.path,()=>{});
app.get('https://a:b@private.net/x',()=>{});
""",
        }
    )
    assert {(s["path"], s["method"]) for s in data["specs"]} == {
        ("/v1/users/{id}", "GET"),
        ("/v1/users/{id}", "PATCH"),
        ("/api/x", "POST"),
    }
    assert next(s for s in data["specs"] if s["method"] == "GET")["line"] == 6
    assert [s["path"] for s in data["routes"]] == ["/users/:id"]
    assert not any(term in json.dumps(data) for term in ("secret", "private.net", "a:b"))


def test_shadowed_and_unrelated_identifiers_ambiguous_imports_comments_and_syntax():
    data = analyze(
        {
            "app.js": """import express from 'express';
import {Pool} from 'pg';
import {S3Client} from '@aws-sdk/client-s3';
import {GetObjectCommand} from 'unrelated';
import wrong from './dupe';
const c=new S3Client({});
c.send(new GetObjectCommand({Bucket:'never'}));
const p = new Pool({host:process.env.PGHOST});
function f(p){ p.query('DELETE FROM nowhere'); }
const app = express();
app.get('/real', f);
app.use('/missing',wrong);
function more(app){ app.post('/wrong',f); }
// app.get('/not-a-route',f);
const s="p.query('UPDATE table')";
""",
            "dupe.ts": "export default 1",
            "dupe.js": "export default 2",
            "other.ts": """const app={get(){},post(){}};
app.get('/wrong',()=>{});
function f(){ const c=new S3Client(); c.send(new GetObjectCommand({Bucket:'bad'})); }
""",
            "bad.js": "function f( {",
            "bad.yaml": "openapi: 3\npaths: [",
        }
    )
    assert sorted(data["errors"]) == ["bad.js", "bad.yaml"]
    assert [r["path"] for r in data["routes"]] == ["/real"]
    assert not data["operations"]


def test_router_mounts_are_unique_per_app_and_safe_in_cycles():
    data = analyze(
        {
            "demo.js": """const express=require("express");
const api=express.Router(), v=express.Router();
const a=express(), b=express();
a.use('/one',api); b.use('/two',api);
api.use('/v1',v);
v.use('/loop',api);
v.post('/items',function save(req,res){});
a.listen(80); b.listen(81);"""
        }
    )
    assert {(r["port"], r["path"]) for r in data["routes"]} == {
        (80, "/one/v1/items"),
        (81, "/two/v1/items"),
    }


def test_changed_options_and_multiple_environment_candidates_are_not_joined():
    data = analyze(
        {
            "data.js": """import {Pool} from 'pg';
import {S3Client,GetObjectCommand} from '@aws-sdk/client-s3';
import AWS from 'aws-sdk';
const store=new AWS.S3(), s3=new S3Client({});
const opt={Bucket:'old'}, alias=opt;
alias.Bucket=process.env.OTHER;
store.getObject(opt);
const args={Bucket:'old'};
args['Bucket']='new';
s3.send(new GetObjectCommand(args));
const db=new Pool({host:process.env.PRIMARY??process.env.OTHER});
db.query('select 1');
"""
        }
    )
    assert len(data["operations"]) == 3
    assert all(
        s.get("reason") and not s.get("env") and not s.get("target") for s in data["operations"]
    )


def test_lexical_shadowing_invalid_import_candidates_and_unreachable_code():
    data = analyze(
        {
            "app.js": """const express=require('express'),app=express();
const api=require('./mod');app.use('/api',api);
const {Pool}=require('pg'),db=new Pool({host:process.env.PRIMARY});
function x(items){ const [db]=items; db.query('DELETE FROM foo'); }
function y(items){ if(items){var db=resolve(items);} db.query('DELETE FROM foo'); }
(function db(){db.query('DELETE FROM foo')})();
if(false)db.query('DELETE FROM foo');
app.listen(3000+1);
app.get('/v'+(1+1),()=>{});
app.get('/user/ABCDefghijklmnopqrstuvwxyz123456789',()=>{});
""",
            "mod.js": "function bad(){",
            "mod.ts": """import {Router} from 'express';
const r=Router();r.get('/orders',()=>{});export default r;""",
        }
    )
    assert data["errors"] == ["mod.js"]
    assert not data["operations"]
    assert [r["path"] for r in data["routes"]] == ["/v2"]
    assert data["listeners"][0]["port"] == 3001


def test_openapi_operation_and_path_overrides_do_not_invent_unprefixed_apis():
    data = analyze(
        {
            "spec.yml": """openapi: 3.1.0
servers:
  - url: /v1
  - url: /v2
paths:
  /orders:
    get: {}
    post:
      servers: [{url: /v3}]
  /b:
    servers: [{url: /b-override}]
    get: {}
"""
        }
    )
    assert {(s["method"], s["path"]) for s in data["specs"]} == {
        ("GET", "/v1/orders"),
        ("GET", "/v2/orders"),
        ("POST", "/v3/orders"),
        ("GET", "/b-override/b"),
    }


def test_dynamodb_document_clients_and_s3_commands():
    data = analyze(
        {
            "app.ts": """import {DynamoDBClient} from '@aws-sdk/client-dynamodb';
import {DynamoDBDocumentClient,GetCommand} from '@aws-sdk/lib-dynamodb';
import {S3Client,GetObjectCommand} from '@aws-sdk/client-s3';
import AWS from 'aws-sdk';
const a=new AWS.DynamoDB.DocumentClient();
const d=DynamoDBDocumentClient.from(new DynamoDBClient({}));
const s3=new S3Client({});
a.put({TableName:"TABLE"});
d.send(new GetCommand({TableName:process.env.TABLE}));
s3.send(new GetObjectCommand({Bucket:process.env.S3_BUCKET}));
"""
        }
    )
    assert [(s["operation"], s.get("env") or s.get("target")) for s in data["operations"]] == [
        ("PutItem", "TABLE"),
        ("GetItem", "TABLE"),
        ("GetObject", "S3_BUCKET"),
    ]


def test_middleware_respects_mount_path_and_order_and_reports_dynamic_paths():
    data = analyze(
        {
            "router.js": """const express=require('express'),app=express(),r=express.Router();
const pg=require('pg'),db=new pg.Pool({host:process.env.HOST});
function auth(req,res,next){db.query('SELECT 1');next()}
function read(req,res){}
app.use('/api/users',auth);
app.get('/api/users2',read);
app.use('/api',r);
r.get('/users/:id',read);
app.use('/api',auth);
app.use(process.env.PRIVATE,r);
app.get(process.env.SECRET,read);
"""
        }
    )
    routes = {r["path"]: r for r in data["routes"]}
    assert set(routes) == {"/api/users/:id", "/api/users2"}
    assert [s["label"] for s in routes["/api/users2"]["steps"]] == ["read"]
    assert [s["label"] for s in routes["/api/users/:id"]["steps"] if not s.get("reason")] == [
        "auth",
        "PostgreSQL SELECT",
        "read",
    ]
    assert [s["line"] for s in data["issues"]] == [10, 11]
    assert not any(k in json.dumps(data) for k in ["PRIVATE", "SECRET"])


def test_caller_indexes_follow_direct_calls_not_previous_sibling_or_branch():
    result = analyze(
        {
            "app.js": """import express from 'express';
import {first} from './first';
import {second} from './second';
const app=express();
app.get('/v',(req,res)=>{first();second();res.end()});
app.get('/branch',function check(){},(req,res)=>{
  if(req.user){first()}else{second()}
  missing();
});""",
            "first.js": """import {Pool} from 'pg';
const db=new Pool();
export function first(){db.query('SELECT 1')}""",
            "second.js": """import AWS from 'aws-sdk';
const s3=new AWS.S3();
export function second(){s3.getObject({Bucket:'files'})}""",
        }
    )
    siblings, branches = [r["steps"] for r in result["routes"]]
    assert [s["file"] for s in siblings] == [
        "app.js",
        "first.js",
        "first.js",
        "second.js",
        "second.js",
    ]
    assert [s.get("caller") for s in siblings] == [None, 0, 1, 0, 3]
    assert [s.get("caller") for s in branches] == [None, None, 1, 2, 1, 4, 1]
    assert branches[2]["branch"] != branches[4]["branch"]
    assert "caller" not in siblings[0] and all("caller" not in row for row in branches[:2])
    assert all("caller" not in op for op in result["operations"])
