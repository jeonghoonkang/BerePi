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
test('DB history renders KST dates, escaped paths, missing backups and full revisions',async()=>{
 const h=setup();
 h.context.esc=value=>String(value).replaceAll('<','&lt;');
 h.element('db_event').value='migration';
 h.context.api=async path=>{
   assert.equal(path,'/api/storage-limits/db-history?page=1&event=migration');
   return {page:1,pages:2,total:11,rows:[{event:'migration',layout_version:1,commit_hash:'a'.repeat(40),
    committed_at:'2026-01-01T01:00:00+09:00', recorded_at:'2026-01-01T00:00:00Z',dirty:1,
    git_url:'https://example.org/test.git',backup_path:'/<test>/backup',backup_exists:false}]};
 };
 await h.context.loadDbHistory(1);
 const html=h.element('db_history_rows').innerHTML;
 for(const text of ['마이그레이션','a'.repeat(40),'09:00:00','01:00:00','미커밋 변경 있음','example.org','폴더 없음','&lt;test>'])
   assert.ok(html.includes(text),text);
 assert.equal(h.element('db_prev').disabled,true);
 assert.equal(h.element('db_next').disabled,false);
 h.context.api=async()=>({page:1,pages:1,total:0,rows:[]});
 await h.context.loadDbHistory(1);
 assert.match(h.element('db_history_rows').innerHTML,/이력이 없습니다/);
});

test('backup selector requires confirmation and clears the restore password',async()=>{
 const h=setup(), select=h.element('backup_choice'), password=h.element('backup_password');
 const backup={id:'memory.backup-1',kind:'manual',path:'/srv/memory.backup-1',size:1024,created:'2026-01-01T00:00:00Z'};
 h.context.Option=class {constructor(text,value){this.text=text;this.value=value;}};
 select.replaceChildren=()=>{select.selectedOptions=[];};
 select.add=option=>select.selectedOptions.push(option);
 h.context.window={confirm:()=>false};
 const requests=[];
 h.context.api=async (url,options)=>{
   if(options) requests.push([url,JSON.parse(options.body)]);
   return {items:[backup],backup,rows:[],page:1,pages:1,total:0,limits:{}};
 };
 h.context.loadPhotoLimits=()=>{};
 h.context.browseMemories=()=>{};
 await h.context.loadMemoryBackups();
 assert.ok(h.element('backup_restore').disabled);
 await h.context.changeMemoryBackup(false);
 assert.equal(select.value,backup.id);
 assert.equal(h.element('backup_path').textContent,backup.path);
 password.value='secret';
 await h.context.changeMemoryBackup(true);
 assert.equal(password.value,'');
 assert.equal(requests.length,1);
 password.value='secret';
 h.context.window.confirm=()=>true;
 await h.context.changeMemoryBackup(true);
 assert.equal(password.value,'');
 assert.deepEqual(requests[1],['/api/memory-backups/restore',{id:backup.id,password:'secret',confirmed:true}]);
 assert.match(h.element('backup_status').textContent,/복원 전 자동 백업/);
 select.value=backup.id;
 h.context.window.location={assign:url=>assert.equal(url,'/api/memory-backups/download?id='+backup.id)};
 h.context.downloadMemoryBackup();
 password.value='secret';
 await h.context.changeMemoryBackup('delete');
 assert.equal(password.value,'');
 assert.deepEqual(requests[2],['/api/memory-backups/delete',{id:backup.id,password:'secret',confirmed:true}]);
 assert.equal(select.value,'');
 assert.ok(h.element('backup_delete').disabled);
 assert.ok(h.element('backup_download').disabled);
});

test('uploaded ZIP restore sends binary only after password and confirmation',async()=>{
 const h=setup(), file={name:'memory.zip',size:1024};
 h.element('backup_upload_file').files=[file];
 h.element('backup_upload_password').value='한글 password';
 h.context.window={confirm:()=>false};
 await h.context.uploadMemoryBackup();
 assert.equal(h.calls.length,0);
 assert.equal(h.element('backup_upload_password').value,'');
 h.element('backup_upload_password').value='한글 password';
 h.context.window.confirm=()=>true;
 let request;
 h.context.api=async(url,options)=>{
   request={url,options};
   if(url.endsWith('/upload-preview')) return {preview:{created:'2026-01-01T00:00:00Z',memory_count:12,photo_count:2,owner_count:3,archive_digest:'a'.repeat(64)}};
   return {backup:{id:'auto',path:'/automatic'}};
 };
 for(const name of ['loadDbHistory','loadStorageLimits','loadCategoryLimits','loadPhotoLimits','browseMemories','refreshBackupChoices']) h.context[name]=async()=>{};
 h.element('backup_upload_password').value='한글 password';
 await h.context.previewMemoryBackup();
 assert.match(h.element('backup_upload_info').textContent,/12건/);
 assert.match(h.element('backup_upload_info').textContent,/KST/);
 assert.equal(h.element('backup_upload_restore').disabled,false);
 h.element('backup_upload_password').value='한글 password';
 await h.context.uploadMemoryBackup();
 assert.equal(request.url,'/api/memory-backups/upload-restore');
 assert.equal(request.options.body,file);
 assert.equal(request.options.headers['X-Memory-Restore-Password'],encodeURIComponent('한글 password'));
 assert.equal(request.options.headers['X-Memory-Restore-Confirmed'],'true');
 assert.equal(h.element('backup_upload_password').value,'');
 assert.match(h.element('backup_status').textContent,/자동 백업/);
 assert.equal(h.element('backup_upload_restore').disabled,true);
});

test('uploaded ZIP restore reports rejection and unlocks inputs',async()=>{
 const h=setup();
 h.context.window={confirm:()=>true};
 h.element('backup_upload_file').files=[{name:'wrong.txt',size:100}];
 h.element('backup_upload_password').value='secret';
 await h.context.uploadMemoryBackup();
 assert.equal(h.calls.length,0);
 h.element('backup_upload_file').files=[{name:'backup.zip',size:100}];
 h.element('backup_upload_password').value='secret';
 h.context.api=async()=>({preview:{created:null,memory_count:1,photo_count:0,owner_count:1,archive_digest:'b'.repeat(64)}});
 await h.context.previewMemoryBackup();
 h.element('backup_upload_password').value='secret';
 h.context.api=async()=>{throw Error('암호 오류');};
 await h.context.uploadMemoryBackup();
 assert.match(h.element('backup_status').textContent,/복원 실패/);
 assert.equal(h.element('backup_upload_file').disabled,false);
 assert.equal(h.element('backup_upload_password').value,'');
});

test('settings-only restore requires preview selection password and confirmation',async()=>{
 const h=setup(),file={name:'backup.zip',size:100};
 h.context.window={confirm:()=>true};
 h.element('backup_upload_file').files=[file];
 h.element('backup_upload_password').value='secret';
 let sent;
 h.context.api=async(url,options)=>{
   if(url.endsWith('/upload-preview')) return {preview:{server_list_included:true,priorities_included:true,server_count:2,archive_digest:'c'.repeat(64)}};
   sent={url,options};return {backup:{id:'auto',path:'/automatic'}};
 };
 for(const name of ['loadDbHistory','loadStorageLimits','loadCategoryLimits','loadPhotoLimits','browseMemories','refreshBackupChoices']) h.context[name]=async()=>{};
 await h.context.previewMemoryBackup();
 assert.equal(h.element('backup_upload_settings').disabled,false);
 h.element('backup_upload_password').value='secret';
 await h.context.uploadMemoryBackup(true);
 assert.equal(sent,undefined);
 assert.match(h.element('backup_status').textContent,/설정을 선택/);
 h.element('backup_restore_priorities').checked=true;
 h.element('backup_upload_password').value='secret';
 await h.context.uploadMemoryBackup(true);
 assert.equal(sent.url,'/api/memory-backups/upload-settings');
 assert.equal(sent.options.headers['X-Restore-Servers'],'false');
 assert.equal(sent.options.headers['X-Restore-Priorities'],'true');
 assert.equal(sent.options.headers['X-Memory-Archive-Digest'],'c'.repeat(64));
 assert.equal(h.element('backup_upload_password').value,'');
 assert.match(h.element('backup_status').textContent,/LLM 설정 복원 완료/);
});
