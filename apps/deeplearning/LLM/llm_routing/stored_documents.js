async function resolveStoredDocumentFiles(payload) {
  if (payload.files?.length || payload.images?.length) return payload;
  let text = payload.prompt || '';
  if (!text && Array.isArray(payload.messages)) {
    const message = [...payload.messages].reverse().find(row=>row.role==='user');
    text = typeof message?.content==='string' ? message.content : '';
  }
  text = text || payload.instruction || '';
  const data = await api('/api/documents/resolve', {method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({prompt:text})});
  const ids=[];
  for (const group of data.groups) {
    const candidates=group.candidates;
    if (!candidates.length) throw new Error(`${group.name}: 원본이 삭제되었습니다. 파일을 다시 업로드하세요.`);
    let chosen=candidates[0];
    if (candidates.length>1) {
      const value=window.prompt(`같은 이름의 원본이 여러 개입니다: ${group.name}\n`+candidates.map((row,index)=>`${index+1}. ${new Date(row.created_at*1000).toLocaleString()} · ${row.bytes} bytes · ${row.id}`).join('\n')+'\n사용할 번호를 입력하세요.');
      if (value===null) throw new Error('파일 선택을 취소했습니다.');
      const index=Number(value)-1;
      if (!Number.isInteger(index)||index<0||index>=candidates.length) throw new Error('올바른 파일 번호를 입력하세요.');
      chosen=candidates[index];
    }
    ids.push(chosen.id);
  }
  return ids.length ? {...payload,stored_file_ids:ids} : payload;
}
