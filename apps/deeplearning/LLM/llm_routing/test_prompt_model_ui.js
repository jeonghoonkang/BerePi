// Run: node --test test_prompt_model_ui.js
const {test} = require('node:test');
const assert = require('node:assert/strict');
const vm = require('node:vm');
const {execFileSync} = require('node:child_process');

const html = execFileSync('python3', ['-c', 'import server_routing; print(server_routing.INDEX_HTML)'], {
  cwd: __dirname, encoding: 'utf8', maxBuffer: 2 * 1024 * 1024,
});
const script = html.split('<script>')[1].split('</script>')[0];
function section(start, end) {
  return script.slice(script.indexOf(start), script.indexOf(end, script.indexOf(start)));
}
function setup() {
  const elements = {};
  const saved = new Map();
  const calls = [];
  const targets = [
    {id:'mac', host:'192.168.1.10', port:26000, model:'qwen3.8:27b-q4_K_M'},
    {id:'spark', host:'192.168.1.20', port:26000, model:'qwen3.8-flash-next:125b-a6b-q4_K_M'},
  ];
  const context = vm.createContext({
    document: {getElementById(id) {
      return elements[id] ||= {value:'', textContent:'', innerHTML:'', disabled:false, checked:id === 'image_continue', options:[{textContent:'Mac'}], selectedIndex:0, focus() {}};
    }, querySelectorAll:() => []},
    localStorage: {getItem:key => saved.get(key) || null, setItem:(key,value) => saved.set(key,value), removeItem:key => saved.delete(key)},
    state: {targets}, esc:String, testModelLookupKey:null, testModelLookupSequence:0,
    selectedTestTargetId:'', promptAttachments:[],
    syncConnectionMonitors:() => {},
    imageTurns:[], imageParentId:'', imageConversationServer:'', imageConversationBusy:false,
    promptHistoryEnabled:() => false,
    imageData:async file => ({dataUrl:file.dataUrl}),
    api:async (url, options) => {
      calls.push({url, payload:JSON.parse(options.body)});
      return {models:['gemma4:31b','qwen3.8:27b-q4_K_M']};
    },
    performance:{now:() => 0}, window:{setInterval:() => 1, clearInterval:() => {}},
    setAnswer:() => {}, promptResponseDetails:() => '', selectedTargetLabel:() => '',
    rememberPromptExchange:async () => {}, refresh:async () => {},
  });
  vm.runInContext(require('node:fs').readFileSync(require.resolve('./pdf_prompt.js'), 'utf8'), context);
  for (const [start,end] of [
    ['async function loadPromptTestModels(', 'function renderAutoTargetRows('],
    ['async function promptTestPayload(', 'async function rememberPromptExchange('],
    ['async function sendPrompt(', 'function selectedTargetLabel('],
    ['async function generateImage(', 'function renderGcpStatus('],
  ]) vm.runInContext(section(start,end),context);
  return {context, elements, saved, calls, get:id => context.document.getElementById(id)};
}

test('all embedded browser JavaScript parses', () => new vm.Script(script));

test('saved target lookup, default model, manual choice and refresh preservation', async () => {
  const h=setup();
  h.get('test_target').value='mac';
  await h.context.loadPromptTestModels();
  assert.deepEqual(h.calls[0].payload, {target_id:'mac'});
  assert.equal(h.get('test_model').value,'qwen3.8:27b-q4_K_M');
  assert.equal(h.get('test_model').disabled,false);
  h.get('test_model').value='gemma4:31b';
  h.saved.set('llmRoutingTestModel:mac','gemma4:31b');
  await h.context.loadPromptTestModels();
  assert.equal(h.calls.length,1); // periodic status refresh must not reset choice
  await h.context.loadPromptTestModels(true);
  assert.equal(h.calls.length,2);
  assert.equal(h.get('test_model').value,'gemma4:31b');
});

test('late server response cannot replace a newer server model list', async () => {
  const h=setup();
  let resolveMac;
  h.context.api=async (_url, options) => {
    if (JSON.parse(options.body).target_id === 'mac') return new Promise(resolve => {resolveMac=resolve;});
    return {models:['spark-model']};
  };
  h.get('test_target').value='mac';
  const first=h.context.loadPromptTestModels();
  h.get('test_target').value='spark';
  await h.context.loadPromptTestModels();
  resolveMac({models:['old-mac-model']});
  await first;
  assert.equal(h.get('test_model').value,'spark-model');
});

test('lookup failure blocks send; automatic routing clears stale model selection', async () => {
  const h=setup();
  h.get('test_target').value='mac';
  h.context.api=async () => {throw new Error('unreachable');};
  await h.context.loadPromptTestModels();
  assert.equal(h.get('test_model').disabled,true);
  h.context.api=async () => {throw new Error('must not dispatch');};
  await h.context.sendPrompt();
  assert.match(h.get('test_status').textContent,/모델 목록 조회 완료/);
  h.get('test_target').value='';
  await h.context.loadPromptTestModels();
  assert.match(h.get('test_model').innerHTML,/자동 선택된 서버/);
});

test('selected model, typed prompt and clipboard image travel in one request', async () => {
  const h=setup();
  h.get('test_target').value='mac';
  await h.context.loadPromptTestModels();
  h.get('test_prompt').value='사진의 글자를 읽어 주세요.';
  h.context.promptAttachments=[{file:{type:'image/png', dataUrl:'data:image/png;base64,aW1hZ2U='}}];
  h.context.api=async (url,options) => {
    h.calls.push({url,payload:JSON.parse(options.body)});
    return {response:'사진 설명'};
  };
  await h.context.sendPrompt();
  const sent=h.calls.at(-1);
  assert.equal(sent.url,'/api/generate');
  assert.equal(sent.payload.target_id,'mac');
  assert.equal(sent.payload.model,'qwen3.8:27b-q4_K_M');
  assert.equal(sent.payload.prompt,'사진의 글자를 읽어 주세요.');
  assert.deepEqual(sent.payload.images,['data:image/png;base64,aW1hZ2U=']);
  h.get('test_prompt').value='';
  const imageOnly=await h.context.promptTestPayload('web-ui');
  assert.equal(imageOnly.prompt,'첨부 이미지를 설명해 주세요.');
});

test('image generation submits explicit dimensions and exposes authenticated JPG preview/download', async () => {
  const h=setup();
  const id='a'.repeat(32);
  h.get('image_prompt').value='A watercolor cat';
  h.get('image_width').value='512';
  h.get('image_height').value='768';
  h.get('image_seed').value='42';
  h.context.api=async (url, options) => {
    h.calls.push({url,payload:JSON.parse(options.body)});
    return {job:{id,status:'completed',width:512,height:768,seed:42,elapsed_seconds:5,image_url:'https://untrusted.example/image.jpg'}};
  };
  await h.context.generateImage();
  assert.equal(h.calls[0].url,'/api/image-generation/jobs');
  assert.deepEqual(h.calls[0].payload,{prompt:'A watercolor cat',width:512,height:768,seed:42});
  const output=h.get('image_result').innerHTML;
  assert.ok(output.includes(`/api/image-generation/images/${id}.jpg`));
  assert.ok(output.includes('?download=1'));
  assert.ok(!output.includes('untrusted.example'));
  assert.equal(h.get('image_generate').disabled,false);
  assert.equal(h.get('image_save').disabled,false);
  assert.equal(h.saved.get('llmRoutingImageJob'),id);
});

test('image generation errors re-enable controls and empty prompt does not dispatch', async () => {
  const h=setup();
  await h.context.generateImage();
  assert.equal(h.calls.length,0);
  h.get('image_prompt').value='cat';
  h.context.api=async () => {throw new Error('FLUX server HTTP 409: busy');};
  await h.context.generateImage();
  assert.match(h.get('image_status').textContent,/409: busy/);
  assert.equal(h.get('image_generate').disabled,false);
  assert.equal(h.get('image_resume').disabled,false);
});

test('recent image job can be resumed after refreshing the page', async () => {
  const h=setup();
  const id='b'.repeat(32);
  h.saved.set('llmRoutingImageJob',id);
  h.context.api=async url => {
    assert.equal(url,`/api/image-generation/jobs/${id}`);
    return {job:{id,status:'completed',width:512,height:512,seed:1}};
  };
  await h.context.resumeImageJob();
  assert.ok(h.get('image_result').innerHTML.includes(`${id}.jpg?download=1`));
  assert.equal(h.get('image_resume').disabled,false);
});

test('image turns continue from the latest image and can branch from an earlier result', async () => {
  const h=setup();
  h.context.activateImageConversation({host:'mac',port:26010});
  const ids=['1'.repeat(32),'2'.repeat(32),'3'.repeat(32)];
  h.get('image_width').value='512'; h.get('image_height').value='512';
  let index=0;
  h.context.api=async (url,options) => {
    const payload=JSON.parse(options.body);
    h.calls.push({url,payload});
    return {job:{id:ids[index++],status:'completed',...payload,seed:1}};
  };
  h.get('image_prompt').value='A red cat';
  await h.context.generateImage();
  assert.equal(h.calls[0].payload.parent_job_id,undefined);
  assert.equal(h.context.imageParentId,ids[0]);
  h.get('image_prompt').value='Make it blue';
  await h.context.generateImage();
  assert.equal(h.calls[1].payload.parent_job_id,ids[0]);
  assert.equal(h.calls[1].payload.prompt,'Make it blue');
  assert.equal(h.context.imageParentId,ids[1]);
  h.context.useImageTurn(ids[0]);
  h.context.reuseImagePrompt(ids[1]);
  assert.equal(h.get('image_prompt').value,'Make it blue');
  assert.equal(h.context.imageParentId,ids[0]);
  await h.context.generateImage();
  assert.equal(h.calls[2].payload.parent_job_id,ids[0]);
  assert.equal(h.context.imageTurns.length,3);
  assert.ok(h.get('image_turns').innerHTML.includes('JPG 다운로드'));
  assert.ok(h.get('image_reference').innerHTML.includes(ids[2]));
});

test('image conversation restores by server and new conversation clears the parent only on this page', () => {
  const h=setup();
  const id='c'.repeat(32);
  h.context.activateImageConversation({host:'mac',port:26010});
  h.context.showGeneratedImage({id,prompt:'A cat',width:512,height:512,seed:1});
  h.context.activateImageConversation({host:'spark',port:26010});
  assert.equal(h.context.imageTurns.length,0);
  assert.equal(h.context.imageParentId,'');
  h.context.activateImageConversation({host:'mac',port:26010});
  assert.equal(h.context.imageParentId,id);
  assert.equal(h.context.imageTurns[0].prompt,'A cat');
  h.context.newImageConversation();
  assert.equal(h.context.imageParentId,'');
  assert.equal(h.context.imageTurns.length,0);
  assert.equal(h.get('image_continue').checked,true);
});

test('failed edit preserves the reference and duplicate submissions do not dispatch', async () => {
  const h=setup();
  const id='d'.repeat(32);
  h.context.showGeneratedImage({id,prompt:'original cat',width:512,height:512,seed:1});
  h.get('image_prompt').value='Change the background';
  let rejectRequest;
  h.context.api=async () => {
    h.calls.push('generate');
    return new Promise((_resolve,reject) => {rejectRequest=reject;});
  };
  const request=h.context.generateImage();
  await h.context.generateImage();
  h.context.newImageConversation();
  assert.equal(h.calls.length,1);
  assert.equal(h.context.imageParentId,id);
  rejectRequest(new Error('edit failed'));
  await request;
  assert.equal(h.context.imageTurns.length,1);
  assert.equal(h.context.imageParentId,id);
  assert.equal(h.get('image_new').disabled,false);
  assert.match(h.get('image_status').textContent,/edit failed/);
});
