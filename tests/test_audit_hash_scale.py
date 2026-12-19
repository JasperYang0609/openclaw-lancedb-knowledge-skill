"""Synthetic >V8 max-string audit surface; no DB, source scan, credentials or API."""
from pathlib import Path
import subprocess

TEMPLATE = Path(__file__).parents[1] / 'openclaw-lancedb-knowledge/assets/knowledge-lancedb-template'


def test_195276_rows_768_vectors_exceed_v8_string_limit_without_corpus_string():
    script = r'''
import assert from 'node:assert/strict';
import { constants } from 'node:buffer';
import crypto from 'node:crypto';
import { auditedRowsSha256 } from './src/cli.js';
const n=195276, vector=new Array(768).fill(0.125), content='bounded metadata '.repeat(256);
const rows=Array.from({length:n},(_,i)=>({id:String(i).padStart(6,'0'),content,vector}));
const expected=crypto.createHash('sha256'); expected.update('[');
let bytes=2;
for(let i=0;i<n;i++) { if(i)expected.update(','); const row=JSON.stringify([rows[i].id,content,vector]);bytes+=Buffer.byteLength(row)+1;expected.update(row); }
expected.update(']');
assert.ok(bytes>constants.MAX_STRING_LENGTH);
const stringify=JSON.stringify;
JSON.stringify=(value,...args)=>{assert.ok(!Array.isArray(value)||value.length<=768,'aggregate stringify forbidden');return stringify(value,...args);};
assert.equal(auditedRowsSha256(rows,['id','content','vector']),expected.digest('hex'));
console.log(JSON.stringify({rows:n,dimensions:768,bytes,maxString:constants.MAX_STRING_LENGTH,ok:true}));
'''
    run = subprocess.run(['node', '--max-old-space-size=128', '--input-type=module', '-e', script], cwd=TEMPLATE, text=True, capture_output=True, timeout=120)
    assert run.returncode == 0, run.stderr[-4000:]
    assert '"ok":true' in run.stdout
