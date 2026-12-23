import test from "node:test"
import assert from "node:assert/strict"
import {restore,serialize} from "../src/editsFile.ts"
test("portable edits validate schema and labels",()=>{
const sample={pins:{a:{x:2,y:3}},levels:{2:{b:{x:1,y:9}}},external:{"manual-123":"web"},hidden:["node"],muted:[],added:[{a:"a",b:"b",label:"手動"}],groups:[]}
assert.deepEqual(restore(serialize(sample)),sample)
for(const patch of [{pins:{a:{x:null,y:1}}},{external:{a:"invalid"}},{added:[{a:"a",b:"b",label:"SQL"}]}])assert.throws(()=>restore(serialize({...sample,...patch})))
assert.throws(()=>restore('{"version":9}'))
})
