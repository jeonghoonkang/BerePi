const {test}=require('node:test');
const assert=require('node:assert/strict');
const vm=require('node:vm');
const fs=require('node:fs');
const source=fs.readFileSync(__dirname+'/service_activity.js','utf8');
function setup(){
 const nodes=new Map(), intervals=[];
 let now=0;
 class Clock extends Date { static now(){return now;} }
 const get=id=>{if(!nodes.has(id)) nodes.set(id,{innerHTML:'',textContent:'',classList:{contains:()=>true}});return nodes.get(id);};
 let reply={requests:[{feature:'document_extract',stage:'21–40페이지',target_name:'GPU Server',host:'192.0.2.1',port:8082,gpu:'GPU 0: RTX 5090',gpu_basis:'configured',model:'real-model',status:'running',model_started_at:100,started_at:99,elapsed_seconds:3,queue_wait_seconds:2,prompt:'<img onerror=bad>'}],recent:[],features:[{id:'document_extract',name:'정보 추출',description:'문서 항목 추출',active:1,queued:0}]};
 const context=vm.createContext({document:{getElementById:get},Date:Clock,api:async()=>{if(reply instanceof Error)throw reply;return reply;},setInterval:fn=>intervals.push(fn),esc:v=>String(v??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]))});
 vm.runInContext(source,context);
 return {context,get,intervals,setTime:n=>now=n,setReply:r=>reply=r};
}
test('service shows executing GPU/model/stage and safely renders prompt',async()=>{
 const h=setup();await h.context.loadServiceActivity();
 const text=h.get('service_activity_rows').innerHTML;
 assert.match(text,/RTX 5090/);assert.match(text,/real-model/);assert.match(text,/21–40페이지/);
 assert.match(text,/모델 실행 중/);assert.match(text,/&lt;img/);assert.doesNotMatch(text,/<img/);
 assert.match(h.get('service_feature_rows').innerHTML,/정보 추출/);
 h.setTime(5000);h.context.renderServiceActivity();
 assert.match(h.get('service_activity_rows').innerHTML,/0시간 0분 8초/);
});
test('failed refresh clears stale active prompts and reports error',async()=>{
 const h=setup();await h.context.loadServiceActivity();h.setReply(new Error('login required'));await h.context.loadServiceActivity();
 assert.match(h.get('service_activity_status').textContent,/login required/);
 assert.doesNotMatch(h.get('service_activity_rows').innerHTML,/real-model/);
});
