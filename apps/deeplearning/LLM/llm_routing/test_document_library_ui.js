const {test} = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const source = fs.readFileSync(__dirname+'/document_library.js','utf8');
function setup() {
  const elements = new Map(), calls = [], saved = new Map(), timers = [];
  const element = id => {
    if (!elements.has(id)) elements.set(id,{value:'',textContent:'',innerHTML:'',disabled:false,files:[]});
    return elements.get(id);
  };
  const id = 'a'.repeat(32);
  const page = {page:1,pages:1,total_count:0,result_limit:1000,chunk_limit:2097152,text_limit:524288000,upload_limit:10737418240,items:[],jobs:[]};
  let answer = async path => {
    if (path === '/api/documents/jobs') return {job:{id}};
    if (path.includes('/jobs/')) return {job:{id,status:'done',result_id:id,progress:'완료'}};
    if (path.includes('/results/')) return {result:{text:'날짜: 2026-12-25\n금액: 10000'}};
    return page;
  };
  const context = vm.createContext({
    document:{getElementById:element},state:{targets:[{id:'target',name:'Vision',model:'vision',enabled:true}]},
    api:async (path, options) => {calls.push({path,options}); return answer(path,options);},
    esc:value=>String(value??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c])),
    promptFileBase64:async()=> 'dGV4dA==',
    window:{confirm:()=>true},
    localStorage:{getItem:k=>saved.get(k)||null,setItem:(k,v)=>saved.set(k,v),removeItem:k=>saved.delete(k)},
    clearTimeout(){},setTimeout(fn){timers.push(fn);return timers.length;}, console
  });
  vm.runInContext(source,context);
  return {context,element,calls,saved,timers,id,page,setAnswer:fn=>answer=fn};
}
test('extract upload carries task and fields and saved result is displayed as text',async()=>{
  const h=setup();
  h.element('doc_file').files=[{name:'invoice.txt',size:4}];
  h.element('doc_task').value='extract';
  h.element('doc_instruction').value='날짜와 금액';
  h.element('doc_target').value='target';
  h.element('doc_model').value='vision';
  h.element('doc_timeout').value='180';
  await h.context.submitDocument();
  const body=JSON.parse(h.calls[0].options.body);
  assert.equal(body.task,'extract');
  assert.equal(body.instruction,'날짜와 금액');
  assert.equal(body.files[0].name,'invoice.txt');
  assert.equal(body.target_id,'target');
  assert.match(h.element('doc_result').textContent,/10000/);
  assert.equal(h.element('doc_submit').disabled,false);
  assert.equal(h.saved.get('llmRoutingDocumentJob'),h.id);
});
test('missing extraction fields and oversized uploads do not submit and controls recover',async()=>{
  const h=setup();
  h.element('doc_file').files=[{name:'x.txt',size:4}];
  h.element('doc_task').value='extract';
  await h.context.submitDocument();
  assert.equal(h.calls.length,0);
  assert.match(h.element('doc_status').textContent,/추출할/);
  h.element('doc_file').files=[{name:'big.pdf',size:21*1024*1024}];
  await h.context.submitDocument();
  assert.equal(h.calls.length,0);
  assert.equal(h.element('doc_submit').disabled,false);
});
test('history escapes names and failures, shows quota and hides deleted original link',async()=>{
  const h=setup();
  h.page.total_count=1;
  h.page.items=[{id:h.id,source_id:h.id,name:'<script>bad</script>',task:'extract',created_at:1,source_available:false,partial:true}];
  h.page.jobs=[{id:h.id,name:'file',status:'error',error:'<img onerror=bad>'}];
  await h.context.loadDocumentPage();
  assert.match(h.element('doc_rows').innerHTML,/&lt;script&gt;/);
  assert.doesNotMatch(h.element('doc_rows').innerHTML,/<script>/);
  assert.match(h.element('doc_rows').innerHTML,/원본 자동 정리됨/);
  assert.doesNotMatch(h.element('doc_rows').innerHTML,/\/uploads\//);
  assert.match(h.element('doc_rows').innerHTML,/최종 통합 미완료/);
  assert.match(h.element('doc_jobs').innerHTML,/&lt;img/);
  assert.match(h.element('doc_storage').textContent,/500\.00 MiB/);
});
test('running job polls and errors remain visible without claiming completion',async()=>{
  const h=setup();
  h.setAnswer(async()=>({job:{status:'running',progress:'20/45페이지'}}));
  await h.context.watchDocumentJob(h.id);
  assert.match(h.element('doc_progress').textContent,/20\/45/);
  assert.equal(h.timers.length,1);
  h.setAnswer(async path=>path.includes('/jobs/')?{job:{status:'error',error:'timeout'}}:h.page);
  await h.context.watchDocumentJob(h.id);
  assert.match(h.element('doc_status').textContent,/timeout/);
  assert.equal(h.element('doc_result').textContent,'');
});

test('deletion requires confirmation and clears stored job after success',async()=>{
  const h=setup();
  h.context.window.confirm=()=>false;
  await h.context.deleteDocumentResult(h.id);
  assert.equal(h.calls.length,0);
  h.context.window.confirm=()=>true;
  h.saved.set('llmRoutingDocumentJob',h.id);
  h.setAnswer(async path=>path.endsWith('/delete')?{message:'삭제 완료'}:h.page);
  await h.context.deleteDocumentResult(h.id);
  assert.equal(JSON.parse(h.calls[0].options.body).confirmed,true);
  assert.equal(h.calls[0].options.method,'POST');
  assert.equal(h.saved.has('llmRoutingDocumentJob'),false);
  assert.equal(h.element('doc_status').textContent,'삭제 완료');
});

test('source-only deletion retains displayed TXT and saved job',async()=>{
 const h=setup();h.element('doc_result').textContent='preserved answer';h.saved.set('llmRoutingDocumentJob',h.id);
 let question='';h.context.window.confirm=text=>{question=text;return true;};
 h.setAnswer(async path=>path.endsWith('/delete')?{message:'원본만 삭제'}:h.page);
 await h.context.deleteDocumentResult(h.id,'source');
 assert.equal(JSON.parse(h.calls[0].options.body).mode,'source');
 assert.match(question,/TXT는 그대로 유지/);
 assert.equal(h.element('doc_result').textContent,'preserved answer');
 assert.equal(h.saved.get('llmRoutingDocumentJob'),h.id);
});

test('saved results show start end elapsed and model-to-GPU mappings',async()=>{
 const h=setup();h.page.items=[{id:h.id,source_id:h.id,name:'file',task:'summary',created_at:1020,started_at:1000,finished_at:1015,duration_seconds:15,output_tokens:1234,
 model_usage:[{model:'model-a',gpu:'GPU 0: 5090',gpu_basis:'configured',host:'192.0.2.1',port:8082},{model:'model-b',gpu:'GPU 1: 4090',gpu_basis:'configured',host:'192.0.2.2',port:8082}]}];
 await h.context.loadDocumentPage();const html=h.element('doc_rows').innerHTML;
 assert.match(html,/1,234 토큰/);assert.match(html,/15\.0초/);assert.match(html,/model-a → GPU 0: 5090/);assert.match(html,/model-b → GPU 1: 4090/);
 assert.doesNotMatch(html,/미기록/);
});

test('result heading displays measured output tokens and unknown for older records',async()=>{
 const h=setup();
 h.setAnswer(async()=>({result:{text:'answer',finished_at:1015,output_tokens:1234}}));
 await h.context.openDocumentResult(h.id);
 assert.match(h.element('doc_result_finished').textContent,/출력 토큰: 1,234 토큰/);
 h.setAnswer(async()=>({result:{text:'old'}}));
 await h.context.openDocumentResult(h.id);
 assert.match(h.element('doc_result_finished').textContent,/출력 토큰: 미기록/);
});
