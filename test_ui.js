const fs = require('node:fs');
const vm = require('node:vm');
const assert = require('node:assert/strict');
const nodes = new Map();
const node = s => {
  if (!nodes.has(s)) nodes.set(s, {value:'', checked:true, disabled:false, innerHTML:'', textContent:'', style:{}, classList:{add(){},remove(){},toggle(){}}, scrollIntoView(){}, addEventListener(){}, querySelectorAll(){return [];}});
  return nodes.get(s);
};
const requests = [];
const context = vm.createContext({document:{querySelector:node,querySelectorAll(){return [];}},
  fetch:async (url, options) => {
    requests.push({url, options});
    return {ok:true,json:async () => url === '/api/analyze' ? {job_id:'test'} : {status:'running',lines:[]}};
  }, AbortSignal, URLSearchParams, location:{search:''}, setTimeout(){},clearTimeout(){},setInterval(){},clearInterval(){},
  window:{scrollTo(){}},navigator:{}, console});
let source = fs.readFileSync('ui/app.js','utf8');
source = source.replace(/boot\(\);\s*$/, '');
vm.runInContext(source,context);
(async () => {
  requests.length = 0;
  node('#mid').value = '1234567890'; node('#minutes').value = '6';
  await vm.runInContext('analyze()',context);
  assert.equal(requests[0].url, '/api/analyze', 'the Analyze button must reach the API');
  assert.equal(JSON.parse(requests[0].options.body).match_id, 1234567890);
  assert.equal(requests[1].url, '/api/job/test');
  requests.length = 0;
  node('#mid').value = '912abc7514023';
  await vm.runInContext('analyze()',context);
  assert.equal(requests.length, 0, 'invalid IDs must not be silently rewritten');
  node('#mid').value = '1234567890'; node('#radiantMid').value = 'npc_dota_hero_rubick';
  await vm.runInContext('analyze()',context);
  assert.equal(requests.length, 0, 'partial hero overrides must be rejected');
  node('#direMid').value = 'npc_dota_hero_primal_beast';
  await vm.runInContext('analyze()',context);
  assert.equal(JSON.parse(requests[0].options.body).mid, 'npc_dota_hero_rubick,npc_dota_hero_primal_beast');
  console.log('PASS: analyze submission, strict match ID, incomplete and valid hero overrides');
})().catch(e => { console.error(e); process.exitCode=1; });
