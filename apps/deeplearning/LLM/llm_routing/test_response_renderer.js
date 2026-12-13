const {test} = require('node:test');
const assert = require('node:assert/strict');
const vm = require('node:vm');
const {execFileSync} = require('node:child_process');
const renderer = require('./response_renderer.js');
const html = execFileSync('python3', ['-c','import server_routing; print(server_routing.INDEX_HTML)'], {cwd:__dirname,encoding:'utf8',maxBuffer:2*1024*1024});
const script = html.split('<script>')[1].split('</script>')[0];
const elements = {};
const context = vm.createContext({ResponseRenderer:renderer, document:{getElementById:id => elements[id] ||= {innerHTML:'',dataset:{},classList:{add(){},remove(){}},querySelectorAll:()=>[]}}});
vm.runInContext(script.slice(script.indexOf('function esc('),script.indexOf('async function copyMarkdown(')),context);
vm.runInContext(script.slice(script.indexOf('function renderConnectionIndicator('),script.indexOf('const connectionMonitors =')),context);

test('Markdown and direct media URLs render images and controlled videos',()=>{
  const output=context.renderMarkdown('![사진](https://example.com/image.jpg)\n[영상](https://example.com/movie.mp4?token=x&v=1)\nhttps://example.com/direct.webm');
  assert.match(output,/<img src="https:\/\/example.com\/image.jpg" alt="사진"/);
  assert.match(output,/<video controls preload="none" playsinline/);
  assert.match(output,/token=x&amp;v=1/);
  assert.match(output,/direct.webm/);
});

test('untrusted model HTML and unsafe media URLs remain inert',()=>{
  const output=context.renderMarkdown('<img src=x onerror=alert(1)>\n![x](javascript:alert(1))\n![x](data:image/svg+xml;base64,evil)\n![x](//evil.example/x.jpg)');
  assert.doesNotMatch(output,/<img|<video|<script/);
  assert.match(output,/&lt;img/);
  assert.equal(renderer.mediaUrl('https://example.com/a.jpg" onerror="x'), '');
  assert.equal(renderer.mediaUrl('file:///etc/passwd'), '');
});

test('local authenticated images and raster data images are supported',()=>{
  const output=context.renderMarkdown('![生成](/api/image-generation/jobs/123/image.jpg)\n![inline](data:image/png;base64,aGVsbG8=)');
  assert.match(output,/<img src="\/api\/image-generation/);
  assert.match(output,/<img src="data:image\/png;base64,/);
});

test('Mermaid fences get a diagram placeholder; other code remains escaped',()=>{
  const output=context.renderMarkdown('```mermaid\nflowchart LR\nA[시작] --> B[완료]\n```\n```html\n<script>alert(1)</script>\n```');
  assert.match(output,/class="mermaid-source"/);
  assert.match(output,/A\[시작\] --&gt; B\[완료\]/);
  assert.match(output,/class="language-html"/);
  assert.doesNotMatch(output,/<script>/);
  assert.doesNotMatch(context.renderMarkdown('`![x](https://example.com/x.jpg)`'),/<img/);
});

test('source/preview switching preserves original Markdown',()=>{
  const source='![사진](https://example.com/p.jpg)';
  context.setMarkdownContent('answer',source);
  assert.match(elements.answer.innerHTML,/<img/);
  context.setMarkdownMode('answer','source');
  assert.equal(elements.answer.textContent,source);
  context.setMarkdownMode('answer','preview');
  assert.match(elements.answer.innerHTML,/<img/);
  assert.equal(elements.answer.dataset.markdown,source);
});

test('auto lamps distinguish partial model availability and unknown GPUs',()=>{
  const base={state:'red',interval:5000,streak:0,checked_at:0,next_at:5000,total:12,model_connected:11,model_status:'partial',model_ok:false,gpu_ok:null,gpu_status:'unknown',gpu_unknown:12};
  context.renderConnectionIndicator('test',base);
  assert.match(elements.connection_test.innerHTML,/connection-lamp partial/);
  assert.match(elements.connection_test.innerHTML,/일부 정상 \(11\/12\)/);
  assert.match(elements.connection_test.innerHTML,/GPU 미확인 \(12\/12\)/);
  assert.doesNotMatch(elements.connection_test.innerHTML,/연결 실패/);
  context.renderConnectionIndicator('test',{...base,model_status:'failed'});
  assert.match(elements.connection_test.innerHTML,/모델 전체 실패/);
  context.renderConnectionIndicator('test',{...base,model_status:'all',model_ok:true});
  assert.match(elements.connection_test.innerHTML,/모델 전체 정상/);
});

test('image generation labels are model independent',()=>{
  assert.match(html,/<h2>이미지 생성<\/h2>/);
  assert.match(html,/LLM 서버 주소/);
  assert.match(html,/이미지 생성 모델 IP/);
  assert.doesNotMatch(html,/Qwen 서버 주소 가져오기|FLUX 서버 IP|FLUX\.2 Klein 4B · 이미지 생성/);
});
