import {detail,layered,tiers} from "../src/levels.ts"
import test from "node:test"
import assert from "node:assert/strict"
const nodes=Object.fromEntries(["CloudFront::Distribution","ElasticLoadBalancingV2::LoadBalancer","EC2::Instance","EC2::Instance","RDS::DBCluster","IAM::Role","EC2::Subnet"].map((t,i)=>[String(i),{type:"AWS::"+t,id:String(i),logical_id:t}]))
const input={nodes,lines:[{a:"0",b:"1",label:"HTTPS"},{a:"0",b:"4",label:"依存"},{a:"2",b:"3",label:"依存"},{a:"3",b:"4",label:"SQL"},{a:"2",b:"4",label:"SQL",conditional:true}]}
test("four levels preserve input and conditional relations",()=>{
 assert.deepEqual([1,2,3,4].map(k=>Object.keys(detail(input,k).nodes).length),[4,5,6,7])
 const r=detail(input,1)
 assert.equal(r.lines.length,4)
 assert.equal(r.lines.filter(e=>e.conditional).length,1)
 assert.equal(input.lines.length,5)
 assert.equal(Object.values(r.members).flat().length,5)
 assert.ok(r.lines.every(e=>e.a!==e.b&&r.nodes[e.a]&&r.nodes[e.b]))
})
test("tiers keep arrows, separate columns and route around intermediate nodes",()=>{
const r=detail(input,2)
const layout=layered(tiers(r.nodes),r.lines)
assert.ok(layout.pos[0].x<layout.pos[1].x&&layout.pos[1].x<layout.pos[2].x&&layout.pos[2].x<layout.pos[4].x)
for(const path of layout.paths)for(let i=1;i<path.length;i++){
const a=path[i-1],b=path[i]
assert.ok(a.x===b.x||a.y===b.y)
for(const p of Object.values(layout.pos))assert.ok(Math.max(a.x,b.x)<=p.x||Math.min(a.x,b.x)>=p.x+200||Math.max(a.y,b.y)<=p.y||Math.min(a.y,b.y)>=p.y+86)
}
})
test("network-only and multi-repo summaries keep independent groups",()=>{
const n=nodes[6]
const r=detail({nodes:{a:{...n,id:"a",repository:"a"},b:{...n,id:"b",repository:"b"}},lines:[]},1)
assert.equal(Object.keys(r.nodes).length,2)
})

test("raw terraform helper types stay out of the application view",()=>{
const nodes=Object.fromEntries(["random_password","aws_iam_role_policy_attachment","aws_mq_broker","helm_release","aws_security_group_rule"].map((type,i)=>[i,{id:String(i),type,logical_id:type}]))
assert.deepEqual([1,2,3,4].map(k=>Object.keys(detail({nodes,lines:[]},k).nodes).length),[2,2,3,5])
})

test("orthogonal crossing penalty ignores shared endpoints",async()=>{
const {quality}=await import("../src/levels.ts")
const horizontal=[{x:0,y:5},{x:10,y:5}]
assert.ok(quality([horizontal,[{x:5,y:0},{x:5,y:10}]])>1000000)
assert.equal(quality([horizontal,[{x:10,y:5},{x:10,y:10}]]),15)
})

test("application DB and HTTP appear as different endpoint types",()=>{
const nodes=Object.fromEntries(["Code::Source","Endpoint::HTTP","Endpoint::DB","Endpoint::SQL"].map((t,i)=>[i,{id:String(i),type:"CI::"+t}]))
assert.equal(Object.keys(detail({nodes,lines:[]},1).nodes).length,4)
})

import { applicationGrid } from "../src/levels.ts"
test("file clusters fit multiple columns without hiding shared destinations",()=>{
 const types={}, lines=[]
 for(let i=0;i<43;i++){
 types["s"+i]="CI::Code::Source"; types["d"+i]="CI::Endpoint::HTTP"
 lines.push({a:"s"+i,b:"d"+i})
 }
 types.db="CI::Endpoint::DB";lines.push({a:"s2",b:"db"})
 const l=applicationGrid(types,lines)
 assert.ok(l.w>l.h && l.h<2000)
 assert.equal(Object.keys(l.pos).length,87)
 lines.forEach(({a,b},i)=>{assert.equal(l.paths[i][0].x,l.pos[a].x+200);assert.equal(l.paths[i].at(-1).y,l.pos[b].y+43)})
 assert.equal(applicationGrid(types,[...lines,{a:"s1",b:"db"}]),undefined)
})
