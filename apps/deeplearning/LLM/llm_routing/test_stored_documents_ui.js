const {test}=require('node:test');const assert=require('node:assert/strict');const vm=require('node:vm');const fs=require('node:fs');
const source=fs.readFileSync(__dirname+'/stored_documents.js','utf8');
function run(groups, choice='1'){
 const calls=[];const context=vm.createContext({api:async(path,options)=>{calls.push({path,options});return {groups};},window:{prompt:()=>choice}});vm.runInContext(source,context);return {context,calls};
}
test('duplicate file selection adds explicit source identifier',async()=>{
 const first={id:'a'.repeat(32),created_at:1,bytes:10},second={id:'b'.repeat(32),created_at:2,bytes:20};
 const h=run([{name:'보고서.hwpx',candidates:[first,second]}],'2');
 const data=await h.context.resolveStoredDocumentFiles({prompt:'보고서.hwpx 내용을 추출'});
 assert.equal(data.stored_file_ids[0],second.id);
});
test('deleted original and cancelled selection never dispatch silently',async()=>{
 const h=run([{name:'보고서.hwpx',candidates:[]}]);
 await assert.rejects(h.context.resolveStoredDocumentFiles({prompt:'보고서.hwpx'}),/업로드/);
 const cancelled=run([{name:'보고서.hwpx',candidates:[{id:'a'},{id:'b'}]}],null);
 await assert.rejects(cancelled.context.resolveStoredDocumentFiles({prompt:'보고서.hwpx'}),/취소/);
});
test('explicit attachments bypass stored-file lookup',async()=>{
 const h=run([]);const payload={prompt:'a.txt',files:[{name:'a.txt'}]};
 assert.equal(await h.context.resolveStoredDocumentFiles(payload),payload);assert.equal(h.calls.length,0);
});
