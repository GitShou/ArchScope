import test from "node:test";
import assert from "node:assert/strict";
import {project,drawio} from "../src/share.ts";
const nodes=["first","second"].map(id=>({id,logical_id:"orders-111122223333",annotation:{label:'secret <&"'},type:"AWS::EC2::Instance"}))
const links=[{a:"first",b:"second",label:"PutItem",src:"private.py:7"}]
test("export separates labels and preserves connections",()=>{
for(const level of ["external","public","team"]){
 const projection=project(nodes,links,level)
 const xml=drawio(projection,[{x:0,y:0},{x:250,y:0}])
 assert.doesNotMatch(xml,/secret|111122223333|private.py|first|second/)
 assert.match(xml,/source="n1" target="n2"/)
 if(level==="team")assert.match(xml,/3333/)
 else assert.doesNotMatch(xml,/orders|3333/)
 if(level==="public")assert.doesNotMatch(xml,/PutItem/)
}
})
test("escape XML and reject unknown endpoints",()=>{
 const xml=drawio(project(nodes,links,"local"),[{x:0,y:0},{x:250,y:0}])
 assert.match(xml,/&lt;&amp;&quot;/)
 assert.throws(()=>project(nodes.slice(0,1),links,"external"))
})

import {shortLabel} from "../src/share.ts"
test("long identifiers preserve suffix",()=>{
assert.notEqual(shortLabel("aws_route.public_internet_gateway_ipv6"),shortLabel("aws_route.public_internet_gateway"))
assert.equal(shortLabel("settings.json"),"settings.json")
})
