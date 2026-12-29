const {test}=require('node:test');
const assert=require('node:assert/strict');
const vm=require('node:vm');
const fs=require('node:fs');
function setup(){
 const elements=new Map(),calls=[];
 const element=id=>{if(!elements.has(id))elements.set(id,{value:'',hidden:true,disabled:false,textContent:'',focus(){}});return elements.get(id);};
 const policies={categories:{'명함':{max_count:5,max_bytes:1048576}},memory:{max_file_bytes:2097152,total_text_bytes:0},documents:{result_limit:1000,chunk_bytes:2097152,text_limit:524288000,upload_limit:10737418240}};
 let fail=false;
 const context=vm.createContext({document:{getElementById:element},api:async(path,options)=>{calls.push({path,options});if(fail)throw Error('암호 오류');return {limits:policies[path.split('/').pop()]};}});
 vm.runInContext(fs.readFileSync(__dirname+'/storage_limits.js','utf8'),context);
 return {context,element,calls,setFailure:value=>fail=value};
}
for(const kind of ['memory','documents']){
 test(kind+' limits require a fresh password for each write and clear it on success',async()=>{
  const h=setup();await h.context.loadStorageLimits(kind);
  h.context.showStorageLimitPassword(kind);
  h.element(kind+'_limits_password').value='main-secret';
  await h.context.saveStorageLimits(kind);
  const body=JSON.parse(h.calls[1].options.body);
  assert.equal(body.password,'main-secret');
  assert.equal(h.element(kind+'_limits_password').value,'');
  assert.equal(h.element(kind+'_limits_confirm').hidden,true);
  h.context.showStorageLimitPassword(kind);
  await h.context.saveStorageLimits(kind);
  assert.equal(h.calls.length,2);
 });
 test(kind+' limits retain editable settings after a bad password',async()=>{
  const h=setup();await h.context.loadStorageLimits(kind);h.context.showStorageLimitPassword(kind);
  h.element(kind+'_limits_password').value='wrong';h.setFailure(true);
  await h.context.saveStorageLimits(kind);
  assert.equal(h.element(kind+'_limits_password').value,'');
  assert.equal(h.element(kind+'_limits_apply').disabled,false);
  assert.match(h.element(kind+'_limits_status').textContent,/암호 오류/);
 });
}
test('category form loads and submits the selected path and clears the main password',async()=>{
 const h=setup();
 h.element('category_path').value='명함';
 await h.context.loadCategoryLimits();
 assert.equal(h.element('category_count').value,5);
 assert.equal(h.element('category_size').value,1);
 h.element('category_path').value='업무/회의';
 h.context.renderCategoryLimits();
 assert.equal(h.element('category_count').value,0);
 h.element('category_size').value=2;
 const password={value:'secret'};
 await h.context.saveCategoryLimits({elements:{password}});
 assert.equal(password.value,'');
 assert.deepEqual(JSON.parse(h.calls[1].options.body),{category_path:['업무','회의'],password:'secret',max_bytes:2097152,max_count:0});
});
test('usage table escapes paths and shows shards, limits and totals',()=>{
 const h=setup();
 h.context.esc=value=>value.replaceAll('<','&lt;');
 h.context.renderCategoryUsage([{category:'<tag>',db_path:'/<db>',db_files:['/<db>','/part-000001.sqlite3'],
   count:2,max_count:2,db_bytes:1024,image_bytes:12,ocr_bytes:15,metadata_bytes:10,total_bytes:1061,used_bytes:27,max_bytes:0}]);
 const html=h.element('category_usage_body').innerHTML;
 assert.doesNotMatch(html,/<tag>|<db>/);
 for(const text of ['&lt;tag>','&lt;db>','part-000001','2건 / 2건','at-limit','무제한','전체 합계','1 KiB','27 B'])
   assert.ok(html.includes(text),text);
});
