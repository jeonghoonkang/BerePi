const {test}=require('node:test');
const assert=require('node:assert/strict');
const vm=require('node:vm');
const fs=require('node:fs');
function setup(){
 const elements=new Map(),calls=[];
 const element=id=>{if(!elements.has(id))elements.set(id,{value:'',hidden:true,disabled:false,textContent:'',focus(){}});return elements.get(id);};
 const limits={result_limit:1000,chunk_bytes:2097152,text_limit:524288000,upload_limit:10737418240};
 let error=false;
 const context=vm.createContext({document:{getElementById:element},api:async(path,options)=>{calls.push({path,options});if(error)throw Error('암호 오류');return {limits};}});
 vm.runInContext(fs.readFileSync(__dirname+'/photo_memory_settings.js','utf8'),context);
 return {context,element,calls,setError:value=>error=value};
}
test('limits load and every write asks for a fresh password without retaining it',async()=>{
 const h=setup();await h.context.loadPhotoLimits();
 assert.equal(h.element('photo_limit_chunk').value,2);
 h.context.showPhotoLimitPassword();assert.equal(h.element('photo_limits_confirm').hidden,false);
 h.element('photo_limits_password').value='main-password';
 await h.context.savePhotoLimits();
 const body=JSON.parse(h.calls[1].options.body);
 assert.equal(body.password,'main-password');assert.equal(body.text_limit,524288000);
 assert.equal(h.element('photo_limits_password').value,'');
 assert.equal(h.element('photo_limits_confirm').hidden,true);
 h.context.showPhotoLimitPassword();await h.context.savePhotoLimits();
 assert.equal(h.calls.length,2);
});
test('wrong password clears the input and recovers controls for retry',async()=>{
 const h=setup();await h.context.loadPhotoLimits();h.context.showPhotoLimitPassword();
 h.element('photo_limits_password').value='wrong';h.setError(true);
 await h.context.savePhotoLimits();
 assert.equal(h.element('photo_limits_password').value,'');
 assert.equal(h.element('photo_limits_apply').disabled,false);
 assert.equal(h.element('photo_limits_confirm').hidden,false);
 assert.match(h.element('photo_limits_status').textContent,/암호 오류/);
 h.context.cancelPhotoLimitPassword();assert.equal(h.element('photo_limits_confirm').hidden,true);
});
