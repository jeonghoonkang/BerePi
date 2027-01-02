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
    resolveStoredDocumentFiles:async payload=>payload,
    document: {body:{classList:{toggle(name, enabled) { this[name] = enabled; }}}, getElementById(id) {
      return elements[id] ||= {dataset:{}, value:'', textContent:'', innerHTML:'', disabled:false, checked:id === 'image_continue', options:[{textContent:'Mac'}], selectedIndex:0, focus() {}, addEventListener() {}};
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
    setMarkdownContent:(id, text) => { context.document.getElementById(id).textContent=text; },
    rememberPromptExchange:async () => {}, refresh:async () => {},
  });
  vm.runInContext(require('node:fs').readFileSync(require.resolve('./pdf_prompt.js'), 'utf8'), context);
  for (const [start,end] of [
    ['function esc(', 'function inlineMarkdown('],
    ['let remoteGpuRows = [];', 'function renderTargets('],
    ['let restartPending = false;', 'let telegramBusy = false;'],
    ['let telegramBusy = false;', 'let memoryPage = 1;'],
    ['let memoryPage = 1;', 'function loadPromptHistoryEnabled('],
    ['async function loadPromptTestModels(', 'function renderAutoTargetRows('],
    ['function setModelOptions(', 'async function setTargetEnabled('],
    ['async function promptTestPayload(', 'async function rememberPromptExchange('],
    ['async function sendPrompt(', 'function selectedTargetLabel('],
    ['async function generateImage(', 'function renderGcpStatus('],
  ]) vm.runInContext(section(start,end),context);
  return {context, elements, saved, calls, get:id => context.document.getElementById(id)};
}

test('all embedded browser JavaScript parses', () => new vm.Script(script));

test('remote GPU list filters locally, escapes labels and preserves selection on refresh', async () => {
  const h=setup(), field=key=>h.get('remote_gpu_'+key);
  const peers=[{id:'peer',name:'Router <1>',host:'example',port:4004,api_type:'llm_routing',enabled:true}];
  h.context.syncRemoteRouters(h.context.state.targets);
  assert.equal(field('panel').hidden,true);
  h.context.syncRemoteRouters(peers);
  assert.equal(field('panel').hidden,false);
  assert.match(field('router').innerHTML,/Router &lt;1&gt;/);
  const targets=['ok','error','disabled','unknown','empty'].map((status,i)=>({
    id:String(i),name:'<gpu'+i+'>',status,model:'vision',api_number:i+1,checked_at:1767225600}));
  h.context.api=async (path,options)=>{
    assert.equal(path,'/api/remote-gpu-status');
    h.calls.push(JSON.parse(options.body));
    return {targets};
  };
  field('router').value='peer';
  await h.context.loadRemoteGpus(true);
  assert.deepEqual(h.calls,[{target_id:'peer'}]);
  for(const label of ['연결 정상','연결 오류','사용 안 함','미확인','가용 모델 없음','2026-01-01 09:00:00'])
    assert.ok(field('rows').innerHTML.includes(label),label);
  assert.doesNotMatch(field('rows').innerHTML,/<gpu/);
  field('filter').value='1';
  h.context.renderRemoteGpus();
  h.context.syncRemoteRouters(peers);
  assert.equal(h.calls.length,1);
  await h.context.loadRemoteGpus();
  assert.equal(field('filter').value,'1');
  assert.match(field('rows').innerHTML,/&lt;gpu1&gt;/);
  assert.doesNotMatch(field('rows').innerHTML,/연결 정상/);
  h.context.syncRemoteRouters([]);
  assert.equal(field('panel').hidden,true);
  assert.equal(field('rows').innerHTML,'');
});

test('switching remote routers ignores late data and clears failed lookups', async () => {
  const h=setup(), field=key=>h.get('remote_gpu_'+key);
  let finish;
  h.context.api=()=>new Promise(resolve=>{finish=resolve;});
  field('router').value='first';
  const pending=h.context.loadRemoteGpus(true);
  field('router').value='second';
  h.context.api=async()=>({targets:[{id:'new',name:'Second',status:'ok'}]});
  await h.context.loadRemoteGpus(true);
  finish({targets:[]});
  await pending;
  assert.match(field('rows').innerHTML,/Second/);
  h.context.api=async()=>{throw Error('접속 실패');};
  await h.context.loadRemoteGpus();
  assert.equal(field('rows').innerHTML,'');
  assert.equal(field('refresh').disabled,false);
  assert.match(field('summary').textContent,/접속 실패/);
});

test('saved router lookup uses stored credentials and keeps remote auto selection', async () => {
  const h=setup();
  const peer={id:'peer',host:'192.168.1.10',port:4004,api_type:'llm_routing',model:'auto',enabled:true,password:'********'};
  h.context.state.targets.push(peer);
  h.context.api=async (url, options) => {
    h.calls.push({url,payload:JSON.parse(options.body)});
    return {models:['auto','vision']};
  };
  await h.context.editTarget(peer);
  assert.equal(h.calls[0].payload.target_id, 'peer');
  assert.equal(h.get('selected_gpu').disabled,true);
  assert.equal(h.get('relay_help').hidden,false);
  h.get('test_target').value='peer';
  await h.context.loadPromptTestModels();
  assert.equal(h.get('test_model').value,'auto');
  h.get('host').value='192.168.1.20';
  await h.context.loadModels();
  assert.equal(h.calls.length,2);
  assert.match(h.get('model_status').textContent,/암호를 다시/);
  h.context.clearForm();
  assert.equal(h.get('selected_gpu').disabled,false);
});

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

test('HWPX uploads as a file and does not enter the UTF-8 text decoder', async () => {
  const h=setup();
  h.context.FileReader=class {
    readAsDataURL(file) { this.result='data:application/hwp+zip;base64,'+file.base64; this.onload(); }
  };
  h.context.promptAttachments=[{file:{name:'보고서.hwpx',type:'',base64:'UEs='}}];
  h.get('test_prompt').value='요약해 주세요';
  const body=await h.context.promptTestPayload('test');
  assert.equal(body.prompt,'요약해 주세요');
  assert.equal(body.files[0].name,'보고서.hwpx');
  assert.equal(body.files[0].content_base64,'UEs=');
  h.get('test_prompt').value='';
  assert.equal((await h.context.promptTestPayload('test')).prompt,'첨부 문서를 설명해 주세요.');
});

test('JPEG with missing MIME is preserved and document wording is never inferred from filename', async () => {
  const h=setup();
  h.context.FileReader=class {
    readAsDataURL(file) { this.result='data:application/octet-stream;base64,'+file.base64; this.onload(); }
  };
  h.context.promptAttachments=[{file:{name:'문서.JPEG',type:'',base64:'aW1hZ2U='}}];
  h.get('test_prompt').value='사진 설명';
  const body=await h.context.promptTestPayload('test');
  assert.equal(body.prompt,'사진 설명');
  assert.equal(body.images[0],'data:image/jpeg;base64,aW1hZ2U=');
});

test('memory owner persists across UI routes and accepts a chosen ID', async () => {
  const h=setup();
  h.get('test_prompt').value='기억해 내일 회의';
  const first=await h.context.promptTestPayload('web-ui');
  assert.match(first.user_id,/^browser-/);
  h.get('test_memory_user_id').value='';
  const second=await h.context.promptTestPayload('web-ui-compare');
  assert.equal(second.user_id,first.user_id);
  h.get('test_memory_user_id').value='my-todos';
  const chosen=await h.context.promptTestPayload('web-ui');
  assert.equal(chosen.user_id,'my-todos');
  assert.equal(h.saved.get('llmRoutingMemoryUserId'),'my-todos');
});

test('memory commands send even when the selected backend model is unavailable', async () => {
  const h=setup();
  h.get('test_target').value='mac';
  h.get('test_model').disabled=true;
  h.get('test_prompt').value='기억내용';
  h.context.api=async (url,options) => {
    h.calls.push({url,payload:JSON.parse(options.body)});
    return {response:'기억한 할 일이 없습니다.',model:'routing-memory'};
  };
  await h.context.sendPrompt();
  assert.equal(h.calls.at(-1).payload.prompt,'기억내용');
  assert.equal(h.get('test_status').textContent,'완료');
});

test('memory deletion waits for the browser confirmation and sends approve or cancel', async () => {
  for (const approved of [true,false]) {
    const h=setup();
    h.get('test_prompt').value='기억킬 보고서';
    h.get('test_target').value='mac';
    h.get('test_model').disabled=true;
    let confirmed=false;
    const token='a'.repeat(32);
    h.context.window.confirm=message => {
      assert.match(message,/보고서 제출/);
      assert.equal(h.calls.length,1);
      confirmed=true;
      return approved;
    };
    h.context.api=async (url,options) => {
      const payload=JSON.parse(options.body);
      h.calls.push({url,payload});
      if (h.calls.length===1) return {response:'보고서 제출을 삭제할까요?',
        memory:{confirmation_required:true,confirmation_token:token}};
      assert.equal(confirmed,true);
      assert.equal(payload.prompt,`기억킬 ${approved ? '확인' : '취소'} ${token}`);
      assert.equal(payload.user_id,h.calls[0].payload.user_id);
      assert.equal(payload.images,undefined);
      return {response:approved ? '삭제했습니다.' : '취소했습니다.'};
    };
    await h.context.sendPrompt();
    assert.equal(h.calls.length,2);
    assert.equal(h.get('test_status').textContent,'완료');
  }
});

test('memory tab renders pagination, escaped content and zero-byte file usage', async () => {
  const h=setup();
  assert.match(html,/data-tab="memory">기억<\/button>/);
  h.get('memory_owner').value='my id/&';
  h.context.api=async url => {
    assert.match(url,/user_id=my%20id%2F%26/);
    return {page:1,total_pages:2,total_count:26,page_size:25,max_file_bytes:2097152,total_bytes:1000,
      files:[{name:'memory.sqlite3',bytes:1000},{name:'memory.part-000001.sqlite3',bytes:0}],
      items:[{id:'a'.repeat(32),number:26,created_at:1,content:'<img src=x onerror=alert(1)>'}]};
  };
  await h.context.loadMemoryPage();
  assert.equal(h.get('memory_prev').disabled,true);
  assert.equal(h.get('memory_next').disabled,false);
  assert.match(h.get('memory_items').innerHTML,/&lt;img/);
  assert.doesNotMatch(h.get('memory_items').innerHTML,/<img/);
  assert.match(h.get('memory_storage_info').textContent,/빈 파일 1개/);
  assert.match(h.get('memory_files').textContent,/part-000001.sqlite3: 0 B/);
  assert.equal(h.get('test_memory_user_id').value,'my id/&');
});

test('memory tab saves into the shared owner and refreshes the first page', async () => {
  const h=setup();
  h.get('memory_owner').value='person';
  h.get('memory_content').value='회의 준비';
  h.context.api=async (url,options) => {
    if (!options) return {page:1,total_pages:1,total_count:1,items:[],files:[]};
    const payload=JSON.parse(options.body);
    h.calls.push(payload);
    return {response:'기억했습니다.'};
  };
  await h.context.runMemoryAction('remember');
  assert.equal(h.calls[0].content,'회의 준비');
  assert.equal(h.calls[0].user_id,'person');
  assert.equal(h.get('memory_content').value,'');
  assert.equal(h.get('memory_status').textContent,'완료');
  assert.equal(h.get('memory_owner').disabled,false);
});

test('memory tab item deletion confirms exact preview before approve or cancel', async () => {
  for (const approved of [true,false]) {
    const h=setup();
    h.get('memory_owner').value='person';
    const token='a'.repeat(32);
    h.context.window.confirm=text => {assert.match(text,/회의 준비/);assert.equal(h.calls.length,1);return approved;};
    h.context.api=async (url,options) => {
      if (!options) return {page:1,total_pages:1,total_count:0,items:[],files:[]};
      const payload=JSON.parse(options.body);
      h.calls.push(payload);
      if (payload.action==='delete_preview') return {response:'회의 준비를 삭제할까요?',memory:{confirmation_required:true,confirmation_token:token}};
      return {response:'처리했습니다.'};
    };
    await h.context.runMemoryAction('delete_preview','selected-id');
    assert.equal(h.calls[0].memory_id,'selected-id');
    assert.equal(h.calls[1].action,approved ? 'delete_confirm' : 'delete_cancel');
    assert.equal(h.calls[1].token,token);
    assert.equal(h.calls[1].user_id,'person');
  }
});

test('memory tab ignores late lists for an old owner and recovers controls on errors', async () => {
  const h=setup();
  let resolveFirst;
  h.context.api=async url => {
    if (url.includes('user_id=first')) return new Promise(resolve => {resolveFirst=resolve;});
    return {page:1,total_pages:1,total_count:1,items:[{id:'second-id',number:1,created_at:1,content:'second memory'}],files:[]};
  };
  h.get('memory_owner').value='first';
  const first=h.context.loadMemoryPage();
  h.get('memory_owner').value='second';
  await h.context.loadMemoryPage();
  resolveFirst({page:1,total_pages:1,total_count:99,items:[{content:'old owner memory'}],files:[]});
  await first;
  assert.match(h.get('memory_items').innerHTML,/second memory/);
  assert.doesNotMatch(h.get('memory_items').innerHTML,/old owner/);
  h.context.api=async () => {throw new Error('offline');};
  await h.context.runMemoryAction('summary');
  assert.match(h.get('memory_status').textContent,/offline/);
  assert.equal(h.get('memory_owner').disabled,false);
});

test('telegram tab loads masked settings and status refresh preserves unsaved form values', async () => {
  const h=setup();
  assert.match(html,/data-tab="telegram">텔레그램<\/button>/);
  const data={enabled:true,token_configured:true,allowed_user_ids:['42'],allowed_chat_ids:['-100'],
    target_id:'mac',model:'qwen',request_timeout:180,status:'polling',bot_username:'router_bot',id_only:false};
  h.context.applyTelegramSettings(data);
  assert.equal(h.get('telegram_token').value,'');
  assert.match(h.get('telegram_user_rows').innerHTML,/>\*\*\*<\/td>/);
  assert.equal(h.get('telegram_chats').value,'-100');
  assert.equal(h.get('telegram_target').value,'mac');
  assert.match(h.get('telegram_runtime').textContent,/수신 대기/);
  h.get('telegram_token').value='unsaved-token';
  h.get('telegram_model').value='unsaved-model';
  h.context.api=async () => ({...data,status:'generating'});
  await h.context.refreshTelegramStatus();
  assert.equal(h.get('telegram_token').value,'unsaved-token');
  assert.equal(h.get('telegram_model').value,'unsaved-model');
  assert.match(h.get('telegram_runtime').textContent,/생성 중/);
});

test('telegram save, stop and read-only connection test use separate admin actions', async () => {
  const h=setup();
  h.get('telegram_token').value='123456:'+'A'.repeat(30);
  h.get('telegram_target').value='mac';
  h.context.api=async (url,options) => {
    const payload=JSON.parse(options.body);
    h.calls.push({url,payload});
    return {enabled:payload.enabled || false,token_configured:true,allowed_user_ids:['42','43'],
      allowed_chat_ids:[],target_id:'mac',status:'starting',message:'연결 성공'};
  };
  await h.context.saveTelegramSettings(true);
  assert.equal(h.calls[0].url,'/api/telegram/settings');
  assert.equal(h.calls[0].payload.enabled,true);
  assert.equal(h.calls[0].payload.allowed_user_ids,undefined);
  assert.equal(h.calls[0].payload.target_id,'mac');
  assert.equal(h.get('telegram_token').value,'');
  await h.context.stopTelegram();
  assert.deepEqual(h.calls[1].payload,{enabled:false});
  await h.context.testTelegramConnection();
  assert.equal(h.calls[2].url,'/api/telegram/test');
  assert.deepEqual(h.calls[2].payload,{});
  assert.match(h.get('telegram_action_status').textContent,/연결 성공/);
});

test('telegram network errors leave configuration editable and allow a later retry', async () => {
  const h=setup();
  h.context.api=async () => {throw new Error('offline');};
  await h.context.saveTelegramSettings(false);
  assert.match(h.get('telegram_action_status').textContent,/offline/);
  let retried=false;
  h.context.api=async () => {retried=true;return {message:'연결 성공'};};
  await h.context.testTelegramConnection();
  assert.equal(retried,true);
});

test('telegram page explains automatic reception after reboot and the token waiting state', () => {
  const h=setup();
  assert.match(html,/서버 시작·재시작 시 봇 토큰이 있으면 수신을 자동 시작/);
  h.context.renderTelegramStatus({status:'waiting_token',token_configured:false});
  assert.match(h.get('telegram_runtime').textContent,/봇 토큰 설정 대기/);
});

test('telegram user manager adds, edits notes and deletes with dedicated API actions', async () => {
  const h=setup();
  let users=[],version=0;
  h.context.api=async (url,options) => {
    assert.equal(url,'/api/telegram/users');
    const payload=JSON.parse(options.body);
    h.calls.push(payload);
    if (payload.action==='add') users.push({user_id:payload.user_id,note:payload.note});
    if (payload.action==='update') users=users.map(user => user.user_id===payload.user_id ? {...user,note:payload.note} : user);
    if (payload.action==='delete') users=users.filter(user => user.user_id!==payload.user_id);
    return {users,version:String(++version),message:'저장했습니다.'};
  };
  h.get('telegram_user_id').value='42';
  h.get('telegram_user_note').value='홍길동 · 운영';
  await h.context.saveTelegramUser('add');
  assert.deepEqual(h.calls[0],{action:'add',user_id:'42',note:'홍길동 · 운영'});
  assert.match(h.get('telegram_user_rows').innerHTML,/홍길동/);
  assert.equal(h.get('telegram_user_id').value,'');
  h.context.editTelegramUser('42');
  assert.equal(h.get('telegram_user_id').readOnly,true);
  assert.equal(h.get('telegram_user_update').disabled,false);
  h.get('telegram_user_note').value='홍길동\n개발 담당';
  await h.context.saveTelegramUser('update');
  assert.equal(h.calls[1].action,'update');
  assert.equal(h.calls[1].note,'홍길동\n개발 담당');
  assert.equal(h.get('telegram_user_id').readOnly,false);
  await h.context.deleteTelegramUser('42');
  assert.deepEqual(h.calls[2],{action:'delete',user_id:'42'});
  assert.match(h.get('telegram_user_rows').innerHTML,/허용 사용자가 없습니다/);
});

test('telegram user notes are escaped and background snapshots preserve unsaved edits', () => {
  const h=setup();
  h.context.renderTelegramUsers([{user_id:'42',note:'<img src=x onerror=alert(1)>'}],'2');
  assert.match(h.get('telegram_user_rows').innerHTML,/&lt;img/);
  assert.doesNotMatch(h.get('telegram_user_rows').innerHTML,/<img/);
  h.context.editTelegramUser('42');
  h.get('telegram_user_note').value='작성 중 메모';
  h.context.renderTelegramUsers([{user_id:'42',note:'새 메모'}],'3');
  h.context.renderTelegramUsers([{user_id:'42',note:'오래된 메모'}],'1');
  assert.match(h.get('telegram_user_rows').innerHTML,/새 메모/);
  assert.doesNotMatch(h.get('telegram_user_rows').innerHTML,/오래된 메모/);
  assert.equal(h.get('telegram_user_note').value,'작성 중 메모');
});

test('telegram user validation and duplicate errors keep the current form editable', async () => {
  const h=setup();
  let requests=0;
  h.context.api=async () => {requests++;throw new Error('이미 등록된 사용자 ID');};
  h.get('telegram_user_id').value='42,43';
  await h.context.saveTelegramUser('add');
  assert.equal(requests,0);
  h.get('telegram_user_id').value='42';
  h.get('telegram_user_note').value='보관할 입력';
  await h.context.saveTelegramUser('add');
  assert.equal(requests,1);
  assert.equal(h.get('telegram_user_note').value,'보관할 입력');
  assert.equal(h.get('telegram_user_id').disabled,false);
  assert.match(h.get('telegram_user_status').textContent,/이미 등록/);
});

test('telegram allowed user list can be refreshed without changing the bot settings form', async () => {
  const h=setup();
  h.get('telegram_token').value='unsaved-token';
  h.get('telegram_model').value='unsaved-model';
  h.context.api=async url => {
    assert.equal(url,'/api/telegram/users');
    return {version:'4',users:[{user_id:'77',note:'신규 사용자'}]};
  };
  await h.context.loadTelegramUsers();
  assert.match(h.get('telegram_user_rows').innerHTML,/신규 사용자/);
  assert.equal(h.get('telegram_token').value,'unsaved-token');
  assert.equal(h.get('telegram_model').value,'unsaved-model');
});

test('telegram receipt history renders escaped input, responses and delivery errors', () => {
  const h=setup();
  h.context.renderTelegramMessages({page:2,total_pages:3,total_count:70,limit:300,revision:'r2',file_bytes:1200,
    items:[{id:'1',status:'error',delivery_status:'failed',received_at:'2026-12-05T01:00:00Z',
      user_name:'tester',user_id:'42',chat_id:'42',thread_id:0,bot_username:'router_bot',
      text:'<img src=x onerror=alert(1)>',response:'<script>bad()</script>',error:'timeout',delivery_error:'bot blocked',
      acknowledgement:'<b>잠시 기다려 주세요</b>',acknowledgement_status:'failed',acknowledgement_error:'<notice failed>'}]});
  assert.equal(h.get('telegram_history_prev').disabled,false);
  assert.equal(h.get('telegram_history_next').disabled,false);
  assert.match(h.get('telegram_history_page').textContent,/2 \/ 3/);
  const rendered=h.get('telegram_messages').innerHTML;
  assert.match(rendered,/&lt;img/);
  assert.match(rendered,/&lt;script/);
  assert.doesNotMatch(rendered,/<script>/);
  assert.match(rendered,/전송 실패/);
  assert.match(rendered,/bot blocked/);
  assert.match(rendered,/timeout/);
  assert.match(rendered,/접수 안내 \(전송 실패\)/);
  assert.match(rendered,/&lt;b&gt;잠시 기다려 주세요/);
  assert.match(rendered,/접수 안내 전송 오류: &lt;notice failed&gt;/);
});

test('telegram page shows the 300 record cap and TXT rotation and total storage limits', () => {
  const h=setup();
  h.context.renderTelegramMessages({page:1,total_pages:12,total_count:300,limit:300,file_bytes:1048576,
    archive_files:[{name:'telegram_messages.000001.txt',bytes:2097152}],archive_bytes:2097152,
    archive_file_limit:2097152,total_bytes:3145728,total_limit:314572800,pruned_files:4,
    archive_path:'/data/telegram_messages_archive',items:[]});
  assert.match(h.get('telegram_history_count').textContent,/최근 최대 300건/);
  assert.match(h.get('telegram_history_storage').textContent,/3.00 \/ 300.00 MiB/);
  assert.match(h.get('telegram_history_storage').textContent,/자동 정리 4개/);
  assert.match(h.get('telegram_history_archives').textContent,/파일당 최대 2.00 MiB/);
  assert.match(h.get('telegram_history_archives').textContent,/telegram_messages.000001.txt/);
});

test('telegram status refresh reloads changed messages on the currently selected page', async () => {
  const h=setup();
  h.context.renderTelegramMessages({page:2,total_pages:3,revision:'old',items:[]});
  const paths=[];
  h.context.api=async path => {
    paths.push(path);
    if (path==='/api/telegram') return {status:'polling',history_revision:'new',bot_username:'router_bot',router_ip:'192.0.2.10',router_port:4004};
    return {page:2,total_pages:3,revision:'new',items:[],total_count:55};
  };
  await h.context.refreshTelegramStatus();
  assert.deepEqual(paths,['/api/telegram','/api/telegram/messages?page=2']);
  assert.equal(h.get('telegram_bot_link').href,'https://t.me/router_bot');
  assert.equal(h.get('telegram_bot_link').hidden,false);
  assert.match(h.get('telegram_runtime').textContent,/192.0.2.10:4004/);
  assert.match(h.get('telegram_reply_example').textContent,/@router_bot/);
  assert.match(html,/Telegram에서 테스트하기/);
  assert.match(html,/\/ask 다른 내용 없이 ok만 회신해 주세요/);
  assert.match(html,/\/unknown/);
});

test('telegram history failure is visible and an unsafe bot link is hidden', async () => {
  const h=setup();
  h.context.api=async () => {throw new Error('history offline');};
  await h.context.loadTelegramMessages(1);
  assert.match(h.get('telegram_history_count').textContent,/history offline/);
  h.context.renderTelegramStatus({bot_username:'javascript:alert(1)'});
  assert.equal(h.get('telegram_bot_link').hidden,true);
});

test('restart button waits for a new server instance before reloading the page', async () => {
  const h=setup();
  assert.match(html,/<button id="restart_router"[^>]*onclick="restartRouter\(\)"/);
  let reloaded=false, healthReads=0, posts=0;
  h.context.window.location={reload:() => {reloaded=true;}};
  h.context.window.setTimeout=fn => {fn();return 1;};
  h.context.api=async (url,options) => {
    assert.equal(url,'/api/server/restart');
    assert.equal(options.method,'POST');
    posts++;
    return {instance_id:'old'};
  };
  h.context.restartFetch=async path => {
    if (path==='/health') return {ok:true,instance_id:++healthReads===1 ? 'old' : 'new'};
    assert.equal(reloaded,false);
    return {phase:'pulling'};
  };
  await h.context.restartRouter();
  assert.equal(posts,1);
  assert.equal(healthReads,2);
  assert.equal(reloaded,true);
  assert.equal(h.get('restart_router').disabled,false);
});

test('restart pull failure shows the error and re-enables the button without reloading', async () => {
  const h=setup();
  let reloaded=false;
  h.context.window.location={reload:() => {reloaded=true;}};
  h.context.api=async () => ({instance_id:'old'});
  h.context.restartFetch=async path => path==='/health' ? {ok:true,instance_id:'old'} :
    {phase:'failed',error:'git pull 실패',output:'local changes',log_path:'logs/restart.log'};
  await h.context.restartRouter();
  assert.equal(reloaded,false);
  assert.match(h.get('restart_status').textContent,/git pull 실패/);
  assert.match(h.get('restart_status').textContent,/local changes/);
  assert.equal(h.get('restart_router').disabled,false);
});

test('restart double click issues one request while the first is pending', async () => {
  const h=setup();
  let resolvePost, posts=0;
  h.context.api=async () => {posts++;return new Promise(resolve => {resolvePost=resolve;});};
  h.context.waitForRouterRestart=async () => {};
  const first=h.context.restartRouter();
  await h.context.restartRouter();
  assert.equal(posts,1);
  assert.equal(h.get('restart_router').disabled,true);
  resolvePost({instance_id:'old'});
  await first;
  assert.equal(h.get('restart_router').disabled,false);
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

test('all memories view keeps the active owner and escapes IDs',async()=>{
  const h=setup();
  h.get('test_memory_user_id').value='browser';
  h.context.api=async url=>{
    assert.match(url,/user_id=&page=1&browse=1/);
    return {owners:[{id:'<other>',count:1}],items:[{user_id:'<other>',content:'OCR',metadata:{kind:'photo_ocr'}}]};
  };
  await h.context.openMemoryTab();
  assert.match(h.get('memory_filter').innerHTML,/&lt;other&gt;/);
  assert.match(h.get('memory_items').innerHTML,/사진 OCR/);
  assert.doesNotMatch(h.get('memory_items').innerHTML,/data-memory-delete/);
  assert.equal(h.get('test_memory_user_id').value,'browser');
});

test('memory photo links use each item owner and disappear after original deletion',()=>{
  const h=setup();
  const item={user_id:'telegram:1&2',id:'photo',metadata:{kind:'photo_ocr'},original_bytes:20};
  h.context.renderMemoryPage({items:[item]});
  const html=h.get('memory_items').innerHTML;
  assert.match(html,/사진 썸네일/);
  assert.match(html,/OCR 선택/);
  assert.match(html,/data-preview-url=.*telegram%3A1%262/);
  assert.match(html,/download=1.*원본 다운로드/);
  h.context.renderMemoryPage({items:[{...item,original_bytes:null}]});
  assert.doesNotMatch(h.get('memory_items').innerHTML,/data-preview-url|원본 다운로드/);
});

test('card category renders contact fields alongside OCR', () => {
  const h = setup();
  h.context.renderMemoryPage({page:1,total_pages:1,total_count:1,files:[],
    category:'명함',categories:[{name:'명함',count:1}],
    items:[{id:'card',number:1,created_at:1,category_label:'명함',content:'OCR text',
      metadata:{kind:'photo_ocr',source_url:'https://example.org',business_card:{name:'홍길동',company:'가나다'}}}]});
  assert.equal(h.get('memory_category').value,'명함');
  assert.match(h.get('memory_items').innerHTML,/홍길동.*가나다.*example.org.*OCR text/s);
});

test('Multi-connect background tracks live status even when the router list stays unchanged', () => {
  const {context:c} = setup();
  const targets = [
    {id:'local', enabled:true, api_type:'ollama'},
    {id:'one', enabled:true, api_type:'llm_routing'},
    {id:'two', enabled:true, api_type:'llm_routing'},
  ];
  function check(expected) {
    c.syncRemoteRouters(targets);
    assert.equal(c.document.body.classList['multi-connected'], expected);
  }
  c.state.metrics = {local:{status:'ok'}, one:{status:'error'}};
  check(false);
  c.state.metrics.two = {status:'ok'};
  check(true);
  c.state.metrics.two.status = 'error';
  check(false);
  c.state.metrics.one.status = 'ok';
  check(true);
  targets[1].enabled = false;
  check(false);
});

test('Multi-connect Client isolates failed peers and refreshes only on its tab', async () => {
  const {context:c,get}=setup();
  vm.runInContext(section('function metric(', 'function latestTargetActivity('),c);
  assert.match(html,/data-tab="multiClient">Multi-connect Client/);
  let active=false;
  get('multiClient').classList={contains:()=>active};
  const nodes=[];
  get('clientGroups').appendChild=node=>nodes.push(node);
  c.document.createElement=()=>({firstElementChild:{},lastElementChild:{},remove(){this.removed=true;}});
  c.state.targets.push(...['a','b'].map(id=>({id,enabled:true,api_type:'llm_routing',host:id,port:4004})));
  let calls=0;
  c.api=async (url,options)=>{
    calls++;
    if(JSON.parse(options.body).target_id==='b') throw new Error('offline');
    return {router:{uptime:'2D'},targets:[{id:'gpu',gpu:'RTX <1>',model:'gemma',status:'ok',
      total_response_seconds:62,active_requests:1,pending_queue:3}]};
  };
  await c.refreshClients();
  assert.equal(calls,0);
  active=true;
  await c.refreshClients();
  assert.equal(calls,2);
  const cards=nodes[0].lastElementChild.innerHTML;
  for (const text of ['RTX &lt;1&gt;','gemma','연결 정상','1M 2S','1 / 3','2D']) assert.ok(cards.includes(text),text);
  assert.match(nodes[1].lastElementChild.textContent,/offline/);
  c.state.targets.pop();
  await c.refreshClients();
  assert.ok(nodes[1].removed);
  assert.equal(calls,3);
});

test('memory search in prompt and memory tab displays owner-scoped photo results',async()=>{
  const h=setup(), c=h.context;
  h.get('test_memory_user_id').value='owner:42';
  h.get('test_answer').classList={add:()=>{}};
  h.get('test_prompt').value='기억검색 명함 홍길동';
  h.get('test_target').value='mac';
  h.get('test_model').disabled=true;
  const calls=[];
  c.api=async(url,options)=>{
    calls.push([url,JSON.parse(options.body)]);
    return {response:'홍길동',memory:{action:'search',photos:[{id:'a',number:1}]}};
  };
  await c.sendPrompt();
  assert.equal(h.get('test_answer').textContent,'홍길동');
  assert.match(h.get('test_search_photos').innerHTML,/user_id=owner%3A42&amp;memory_id=a/);
  h.get('memory_search').value='기억 검색 홍길동';
  await c.searchSavedMemories();
  assert.equal(calls[1][1].query,'홍길동');
  assert.match(h.get('memory_search_photos').innerHTML,/원본 다운로드/);
});

test('Telegram masks identifiers but updates the selected account with its full ID', async () => {
  const h = setup();
  const users = [{user_id:'123456789',note:'a'}, {user_id:'987656789',note:'b'}];
  h.context.renderTelegramStatus({bot_id:'1122334455',allowed_users:users,allowed_user_ids:users.map(u=>u.user_id)});
  assert.match(h.get('telegram_runtime').textContent, /Bot ID [*]{3}4455/);
  assert.doesNotMatch(h.get('telegram_runtime').textContent+h.get('telegram_user_rows').innerHTML, /123456789|987656789|1122334455/);
  h.context.editTelegramUser('987656789');
  assert.equal(h.get('telegram_user_id').value,'***6789');
  let saved;
  h.context.mutateTelegramUser=async payload=>{saved=payload;return true;};
  await h.context.saveTelegramUser('update');
  assert.equal(saved.user_id,'987656789');
});
