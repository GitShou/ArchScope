import test from "node:test";
import assert from "node:assert/strict";
import ELK from "elkjs/lib/elk.bundled.js";
test("operation flows from left to right", async () => {
 const graph=await new ELK().layout({id:"root",layoutOptions:{"elk.algorithm":"layered","elk.direction":"RIGHT"},children:["lambda","table"].map(id=>({id,width:180,height:82})),edges:[{id:"op",sources:["lambda"],targets:["table"]}]});
 assert.ok(graph.children[0].x+180 <=graph.children[1].x);
 assert.ok(graph.edges[0].sections.length);
});
