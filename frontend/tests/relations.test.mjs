import test from "node:test"
import assert from "node:assert/strict"
import {combine,positioner} from "../src/relations.ts"
test("preserve direction, conditions and sources",()=>{
const a={a:"a",b:"b",label:"依存",evidence:"x"}
const rows=combine([a,{...a,label:"起動時 EFS",evidence:"y"},{...a,conditional:true,label:"条件付き 依存"},{...a,a:"b",b:"a"}],true)
assert.equal(rows.length,3)
assert.equal(rows[0].evidence,"x / y")
assert.equal(rows[0].label,"起動時 EFS・依存")
})
test("shift colliding labels",()=>{
const place=positioner([]),path=[{x:0,y:60},{x:200,y:60}]
assert.ok(Math.abs(place(path,"関連").y-place(path,"関連").y)>=20)
})
