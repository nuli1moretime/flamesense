// 文件职责：验证按时间、类型和状态聚合候选，保持全部事件可复核。
import assert from 'node:assert/strict';
import fs from 'node:fs';
import ts from '../node_modules/typescript/lib/typescript.js';
const code=ts.transpileModule(fs.readFileSync('frontend/src/eventGrouping.ts','utf8'),{compilerOptions:{target:ts.ScriptTarget.ES2022,module:ts.ModuleKind.ES2022}}).outputText;
const {groupEventCandidates}=await import(`data:text/javascript;base64,${Buffer.from(code).toString('base64')}`);
const event=(id,start,end,type='flame_front',status='pending')=>Object.freeze({id,start_s:start,end_s:end,type,review_status:status,important:true,viewed_evidence:[]});
const input=Object.freeze([event('c',4.1,4.2),event('a',0,1),event('b',3,3.1),event('d',4.3,4.4,'droplet'),event('e',4.5,4.6,'droplet','confirmed'),event('f',9,10)]);
const original=JSON.stringify(input),groups=groupEventCandidates(input);
assert.deepEqual(groups.map(g=>g.map(e=>e.id)),[['a','b','c'],['d'],['e'],['f']]);
assert.equal(JSON.stringify(input),original);
assert.equal(new Set(groups.flat()).size,input.length);
assert.deepEqual(groupEventCandidates([]),[]);
assert.equal(groupEventCandidates([event('x',0,1),event('y',3.001,4)]).length,2);
assert.ok(groups.flat().every(e=>input.includes(e)&&e.important&&e.viewed_evidence.length===0));
console.log(JSON.stringify({passed:6,scope:'candidate grouping preserves identity, evidence gates, input order and separate type/status/time boundaries'}));
