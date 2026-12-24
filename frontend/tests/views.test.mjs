import test from "node:test"
import assert from "node:assert/strict"
import {visible,names} from "../src/views.ts"
test("directional impact excludes siblings, IAM includes direct neighbors",()=>{
const nodes=Object.fromEntries(["Lambda","IAM","S3","Logs"].map((t,i)=>[i,{id:String(i),type:"AWS::"+t+"::X"}]))
const lines=[{a:"0",b:"1",label:"依存"},{a:"1",b:"2",label:"依存"},{a:"3",b:"1",label:"EVENT"}]
const ids=i=>Object.keys(visible({nodes},lines,i,"0").nodes)
assert.equal(names.length,11)
assert.deepEqual(ids(10),["0","1","2"])
assert.deepEqual(ids(6),["0","1","2","3"])
assert.deepEqual(ids(4),["1","3"])
assert.deepEqual(ids(9),[])
assert.deepEqual(ids(7),["1","3"])
})

import {overview} from "../src/views.ts"
import {detail} from "../src/levels.ts"

test("automatic and level-one summary IDs survive changes in group order", () => {
  const all = Array.from({length: 252}, (_, i) => ({
    id: "r" + i, logical_id: i ? "worker" : "server",
    type: i ? "AWS::Lambda::Function" : "AWS::EC2::Instance",
  }));
  const data = rows => ({nodes: Object.fromEntries(rows.map(row => [row.id, row])), lines: []});
  const before = overview(data(all), "");
  const after = overview(data(all), "worker");
  const [server, worker] = Object.keys(before.nodes);
  assert.equal(after.nodes[server], undefined);
  assert.deepEqual(Object.keys(after.nodes), [worker]);
  assert.equal(overview(data(all.slice(2)), "").summary, false);
  const summary = detail(data(all), 1);
  const reordered = detail(data([...all].reverse()), 1);
  assert.deepEqual(summary.nodes, reordered.nodes);
  assert.equal(before.nodes["aggregate-0"], undefined);
  assert.equal(summary.nodes["summary:0"], undefined);
});
test("10k resources collapse and drill down",()=>{
const nodes=Object.fromEntries(Array.from({length:10000},(_,i)=>[i,{id:String(i),logical_id:"job"+i,type:i%2?"AWS::Lambda::Function":"AWS::S3::Bucket"}]))
const lines=Array.from({length:50000},(_,i)=>({a:String(i%10000),b:String((i+1)%10000),conditional:true}))
const result=overview({nodes,lines},"")
assert.equal(Object.keys(result.nodes).length,2)
assert.equal(result.lines.length,2)
assert.equal(result.lines[0].conditional,true)
assert.equal(overview({nodes,lines},"job9999").total,1)
})

test("focus includes exactly one hop in both directions",()=>{
const nodes=Object.fromEntries(["start","api","db","log"].map(id=>[id,{id,logical_id:id,type:"AWS::EC2::Instance"}]))
const lines=[{a:"start",b:"api"},{a:"api",b:"db"},{a:"db",b:"log"}]
const result=overview({nodes,lines},"api",true)
assert.deepEqual(Object.keys(result.nodes).sort(),["api","db","start"])
assert.equal(result.lines.length,2)
})

test("impact view can trace a default root without requiring a selected card", () => {
  const nodes = Object.fromEntries(["unused", "api", "db"].map(id=>[id,{id}]));
  const lines = [{a:"api",b:"db"}];
  const graph = {nodes,code_operations:[{from:"api"}]};
  assert.deepEqual(Object.keys(visible(graph,lines,10,"").nodes),["api","db"]);
  assert.deepEqual(Object.keys(visible(graph,lines,10,"unused").nodes),["unused"]);
  assert.deepEqual(Object.keys(visible({nodes},lines,10,"").nodes),["unused"]);
  assert.deepEqual(visible({nodes:{}},[],10,"").nodes,{});
});
