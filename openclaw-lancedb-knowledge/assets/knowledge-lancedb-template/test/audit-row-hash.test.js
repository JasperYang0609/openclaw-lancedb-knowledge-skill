import test from 'node:test';
import assert from 'node:assert/strict';
import crypto from 'node:crypto';
import { auditedRowsSha256 } from '../src/cli.js';

const legacy = (rows, fields) => crypto.createHash('sha256').update(JSON.stringify([...rows].sort((a,b)=>String(a.id)<String(b.id)?-1:String(a.id)>String(b.id)?1:0).map(r=>fields.map(f=>f==='vector'?Array.from(r.vector?.toArray?.()||r.vector||[]):r[f]??null)))).digest('hex');
test('stream matches exact legacy bytes, nulls, Unicode, escaping, Arrow vectors and ID ordering', () => {
  const rows=[{id:'z',content:'x\\\n"🦞\ud800',vector:{toArray:()=>new Float32Array([0.1,-0,Infinity])}}, {id:'a',content:null,vector:[2,3]}, {id:'ä',vector:[]}];
  const fields=['id','content','missing','vector'];
  assert.equal(auditedRowsSha256([...rows], fields), legacy(rows, fields));
  assert.equal(auditedRowsSha256([...rows].reverse(), fields), legacy(rows, fields));
  const changed=rows.map(r=>({...r})); changed[1].vector=[2,3.001];
  assert.notEqual(auditedRowsSha256(changed,fields),legacy(rows,fields));
});
test('pathological single field refuses rather than partial success', () => {
  assert.throws(()=>auditedRowsSha256([{id:'x',content:'x'.repeat(16*1024*1024+1)}],['id','content']), /safe serialization bound/);
  assert.throws(()=>auditedRowsSha256([{id:'x',vector:new Array(65537)}],['id','vector']), /safe serialization bound/);
});
