/* Safe rich response previews. Raw model HTML is always escaped by the caller. */
const ResponseRenderer = (() => {
  let mermaidLoading;
  let diagramId = 0;
  function mediaUrl(value) {
    const url = String(value || '').trim();
    if (/^https?:\/\/[^\s<>"']+$/i.test(url) || /^\/(?!\/)[^\s<>"']+$/.test(url)) return url;
    if (/^data:image\/(?:png|jpeg|webp|gif);base64,[a-z\d+/=]+$/i.test(url)) return url;
    return '';
  }
  function inline(text, renderText, escape) {
    // Split before escaping, so media labels and URLs cannot inject HTML attributes.
    const pattern = /`[^`\n]+`|(!?)\[([^\]\n]*)\]\(([^\s)]+)\)|https?:\/\/[^\s<>]+/g;
    let html = '', last = 0;
    for (const match of String(text).matchAll(pattern)) {
      html += renderText(text.slice(last, match.index));
      const raw = match[3] || match[0];
      const url = match[0].startsWith('`') ? '' : mediaUrl(raw);
      const video = /\.(?:mp4|webm|ogv|ogg|mov)(?:[?#].*)?$/i.test(url);
      const image = match[1] === '!' || /\.(?:png|jpe?g|webp|gif|avif)(?:[?#].*)?$/i.test(url);
      if (url && (image || video)) {
        const label = escape(match[2] || (video ? '영상' : '이미지'));
        const src = escape(url);
        html += video
          ? `<span class="response-media"><video controls preload="none" playsinline src="${src}" aria-label="${label}"></video><a href="${src}" target="_blank" rel="noopener noreferrer">${label} 열기</a></span>`
          : `<span class="response-media"><a href="${src}" target="_blank" rel="noopener noreferrer"><img src="${src}" alt="${label}" loading="lazy" referrerpolicy="no-referrer"></a></span>`;
      } else html += renderText(match[0]);
      last = match.index + match[0].length;
    }
    return html + renderText(text.slice(last));
  }
  function codeBlock(language, source, escape) {
    if (language.toLowerCase() === 'mermaid') {
      return `<div class="response-diagram"><pre class="mermaid-source">${escape(source)}</pre></div>`;
    }
    return `<pre><code${language ? ` class="language-${escape(language)}"` : ''}>${escape(source)}</code></pre>`;
  }
  function loadMermaid() {
    if (!mermaidLoading) mermaidLoading = new Promise((resolve, reject) => {
      const script = document.createElement('script');
      script.src = '/vendor/mermaid/mermaid.min.js';
      script.onload = () => {
        mermaid.initialize({startOnLoad:false, securityLevel:'strict', suppressErrorRendering:true,
          maxTextSize:50000, maxEdges:500, flowchart:{htmlLabels:false}});
        resolve(mermaid);
      };
      script.onerror = () => { script.remove(); mermaidLoading = null; reject(new Error('Mermaid 파일을 불러오지 못했습니다.')); };
      document.head.appendChild(script);
    });
    return mermaidLoading;
  }
  async function hydrate(element) {
    const nodes = Array.from(element.querySelectorAll('.mermaid-source'));
    if (!nodes.length) return;
    for (const node of nodes) {
      if (node.dataset.rendering) continue;
      node.dataset.rendering = 'true';
      const source = node.textContent;
      try {
        const engine = await loadMermaid();
        if (!node.isConnected) continue;
        const {svg} = await engine.render(`response-diagram-${++diagramId}`, source);
        if (!node.isConnected) continue;
        const preview = document.createElement('div');
        preview.className = 'mermaid-preview';
        preview.innerHTML = svg;
        const details = document.createElement('details');
        const summary = document.createElement('summary');
        summary.textContent = 'Mermaid 원문';
        details.append(summary, node.cloneNode(true));
        node.replaceWith(preview, details);
      } catch (_err) {
        if (node.isConnected) {
          const message = document.createElement('p');
          message.className = 'diagram-error';
          message.textContent = '도표를 표시하지 못했습니다. 아래 Mermaid 원문을 확인하세요.';
          node.before(message);
        }
      }
    }
  }
  return {inline, codeBlock, hydrate, mediaUrl};
})();
if (typeof module !== 'undefined') module.exports = ResponseRenderer;
