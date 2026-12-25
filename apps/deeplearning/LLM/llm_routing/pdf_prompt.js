function isPdf(file) {
  return file.type === 'application/pdf' || Boolean(file.name?.toLowerCase().endsWith('.pdf'));
}

function isHwpx(file) {
  return file.type === 'application/hwp+zip' || file.type === 'application/owpml' || /\.hwpx$/i.test(file.name || '');
}

function promptImageType(file) {
  if (/^image\/(png|jpeg|gif|webp)$/.test(file.type)) return file.type;
  const ext = (file.name || '').match(/\.(jpe?g|png|gif|webp)$/i)?.[1].toLowerCase();
  return ext ? `image/${ext === 'jpg' ? 'jpeg' : ext}` : '';
}

async function promptFileBase64(file) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result).split(',', 2)[1]);
    reader.onerror = () => reject(reader.error || new Error('첨부 파일을 읽지 못했습니다.'));
    reader.readAsDataURL(file);
  });
}

async function sendPromptPages(path, payload) {
  const send = (body, endpoint = path) => api(endpoint, {
    method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body)
  });
  const files = promptAttachments.map(item => item.file).filter(isPdf);
  if (!files.length) return send(payload);
  const pdfjs = await import('/vendor/pdfjs/pdf.min.mjs');
  pdfjs.GlobalWorkerOptions.workerSrc = '/vendor/pdfjs/pdf.worker.min.mjs';
  const documents = [];
  const streams = [];
  const comparing = path === '/api/compare';
  function request(instruction, images, target) {
    const body = {...payload, images, target_id: target || payload.target_id};
    if (payload.messages?.length) {
      const last = payload.messages.at(-1);
      body.messages = [...payload.messages.slice(0, -1), {...last, content: last.content + '\n\n' + instruction}];
    } else {
      body.prompt = (payload.prompt || '') + '\n\n' + instruction;
    }
    return body;
  }
  async function summarize(stream) {
    const ask = async instruction => {
      const data = await send(request(instruction, [], stream.last.target_id), '/api/generate');
      if (!data.response?.trim()) throw new Error('빈 종합 응답입니다.');
      return data;
    };
    let notes = stream.notes.join('\n\n');
    while (notes.length > 16000) {
      const summaries = [];
      for (let offset = 0; offset < notes.length; offset += 12000) {
        const data = await ask('다음 중간 결과를 1500자 이내로 압축하세요. 원래 질문에 필요한 수치, 사실, 페이지 출처를 보존하세요.\n' + notes.slice(offset, offset + 12000));
        summaries.push(data.response);
      }
      const reduced = summaries.join('\n\n');
      if (reduced.length >= notes.length) throw new Error('중간 요약이 입력 길이를 줄이지 못했습니다.');
      notes = reduced;
    }
    return ask('다음 페이지별 분석을 종합해 원래 질문에 대한 문서 전체의 최종 답변을 작성하세요.\n\n' + notes);
  }
  try {
    for (const file of files) {
      const doc = await pdfjs.getDocument({data: await file.arrayBuffer(), isEvalSupported: false}).promise;
      documents.push({doc, name: file.name});
    }
    const pages = documents.reduce((sum, item) => sum + item.doc.numPages, 0);
    const bytes = files.reduce((sum, file) => sum + file.size, 0);
    if ((pages > 20 || bytes > 20 * 1024 * 1024) &&
        !window.confirm(`PDF 총 ${pages}페이지를 한 페이지씩 처리합니다. 오래 걸릴 수 있습니다. 진행할까요?`)) {
      throw new Error('PDF 처리를 취소했습니다.');
    }
    for (const {doc, name} of documents) {
      for (let number = 1; number <= doc.numPages; number++) {
        const label = `${name} · ${number}/${doc.numPages}페이지`;
        document.getElementById('test_status').textContent = label;
        const page = await doc.getPage(number);
        const size = page.getViewport({scale: 1});
        const viewport = page.getViewport({scale: 1600 / Math.max(size.width, size.height)});
        const canvas = document.createElement('canvas');
        canvas.width = Math.ceil(viewport.width);
        canvas.height = Math.ceil(viewport.height);
        await page.render({canvasContext: canvas.getContext('2d'), viewport}).promise;
        const images = [...(payload.images || []), canvas.toDataURL('image/jpeg', 0.92)];
        canvas.width = canvas.height = 0;
        page.cleanup();
        const instruction = label + '\n원래 질문에 필요한 현재 페이지의 사실과 다음 페이지로 이어지는 맥락을 간결하게 정리하세요.';
        if (!streams.length) {
          const data = await send(request(instruction, images));
          for (const row of comparing ? data.results : [data]) {
            streams.push({last: row, notes: [label + '\n' + (row.response || '')], error: row.error});
          }
        } else {
          for (const stream of streams) {
            if (stream.error) continue;
            try {
              const previous = stream.notes.at(-1);
              const body = request(instruction + '\n\n직전 페이지 분석 및 이어지는 문맥:\n' + previous, images, stream.last.target_id);
              stream.last = await send(body, '/api/generate');
              stream.notes.push(label + '\n' + stream.last.response);
            } catch (err) {
              stream.error = label + ' 처리 실패: ' + err.message;
            }
          }
        }
        if (streams.every(stream => stream.error)) break;
      }
      if (streams.every(stream => stream.error)) break;
    }
    document.getElementById('test_status').textContent = '문서 전체 답변 종합 중';
    const results = [];
    for (const stream of streams) {
      try {
        if (stream.error) throw new Error(stream.error);
        const final = await summarize(stream);
        results.push({...stream.last, ...final, ok: true, page_results: stream.notes});
      } catch (err) {
        if (!comparing) throw new Error(err.message + '\n\n' + stream.notes.join('\n\n'));
        results.push({...stream.last, ok: false, error: err.message, page_results: stream.notes});
      }
    }
    return comparing ? {results} : results[0];
  } finally {
    for (const {doc} of documents) await doc.destroy();
  }
}
