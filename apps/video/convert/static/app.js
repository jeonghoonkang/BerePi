const $ = id => document.getElementById(id);
const labels = {running:'변환 중', paused:'중단됨', complete:'완료', failed:'오류'};
let latest, previous, field, directory, root, busy = false;
const node = (tag, text) => {
  const el = document.createElement(tag);
  el.textContent = text;
  return el;
};
function button(text, action) {
  const el = node('button', text);
  el.onclick = action;
  return el;
}
async function api(url, body) {
  const response = await fetch(url, body ? {
    method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(body)
  } : {cache:'no-store'});
  const result = await response.json();
  if (!response.ok) throw Error(result.error || response.statusText);
  return result;
}
function fill(job) {
  $('source').value = job.source;
  $('output').value = job.output;
}
function historyList(data) {
  $('inputs').replaceChildren(...data.inputs.map(path => new Option(path, path)));
  const list = $('history');
  list.replaceChildren();
  if (!data.history.length) list.append(node('p','아직 실행한 명령이 없습니다.'));
  for (const job of data.history) {
    const row = node('div',''), info = node('div','');
    row.className = 'item';
    info.append(node('b',job.source), node('p','→ ' + job.output),
      node('p',new Date(job.started*1000).toLocaleString('ko-KR') + ' · ' + labels[job.status]));
    if (job.command || job.errors.length) {
      const details = node('details','');
      details.append(node('summary','마지막 FFmpeg 명령 및 오류'),
        node('code',[job.command, ...job.errors].filter(Boolean).join('\n')));
      info.append(details);
    }
    row.append(info,button('불러오기', () => {
      fill(job);
      loadFolder(job.source);
      $('source').focus();
    }));
    list.append(row);
  }
}
function estimate(seconds) {
  if (!seconds) return latest.status === 'running' ? '계산 중' : '—';
  const date = new Date(seconds * 1000);
  return date.toLocaleString('ko-KR', {month:'numeric',day:'numeric',hour:'2-digit',minute:'2-digit',second:'2-digit'});
}
function render(data) {
  root = data.root;
  latest = data.history[0];
  const key = JSON.stringify([latest?.started,latest?.status,latest?.command]);
  if (key !== previous) {
    if (!previous && latest) fill(latest);
    if (!previous || latest?.status === 'complete') {
      const saved = sessionStorage.getItem('mp4Folder:'+root);
      if (!previous && saved) loadFolder(saved);
      else if (latest?.status === 'complete') loadFolder(latest.target || latest.output);
      else loadFolder($('source').value || root);
    }
    previous = key;
    historyList(data);
  }
  if (!latest) return;
  const j = latest, running = j.status === 'running';
  $('start').disabled = running;
  $('pause').hidden = !running;
  $('resume').hidden = !['paused','failed'].includes(j.status);
  $('badge').textContent = labels[j.status];
  $('percent').textContent = Math.floor(j.percent)+'%';
  $('bar').value = j.percent;
  $('count').textContent = (j.done+j.skipped+j.failed)+' / '+(j.total || 0)+'개';
  $('file').textContent = (j.file || j.source).split('/').pop() || j.source;
  $('phase').textContent = running ? j.phase+' · '+Math.floor(j.current||0)+'%' +
    (j.resumed ? ' · '+Math.floor(j.resumed)+'초 재사용' : '') :
    '변환 '+j.done+'개 · 건너뜀 '+j.skipped+'개 · 실패 '+j.failed+'개';
  $('eta').textContent = estimate(j.eta);
  $('totalEta').textContent = estimate(j.total === 1 ? j.eta : j.totalEta);
  $('failures').textContent = j.errors.join('\n');
}
async function refresh() {
  if (busy) return;
  busy = true;
  try {
    render(await api('/state'));
    $('connection').className = 'online';
    $('connection').textContent = '로컬 서버 연결됨';
  } catch {
    $('connection').className = '';
    $('connection').textContent = '서버 연결 끊김';
  } finally { busy = false; }
}
async function action(url, body) {
  $('error').textContent = '';
  try { await api(url, body); await refresh(); }
  catch (error) { $('error').textContent = error.message; }
}
$('form').onsubmit = event => {
  event.preventDefault();
  action('/start', {source:$('source').value, output:$('output').value});
};
$('pause').onclick = () => action('/pause',{});
$('resume').onclick = () => {
  fill(latest);
  action('/start',{source:latest.source,output:latest.output});
};
function choose(path) {
  if (field !== $('folder')) field.value = path;
  loadFolder(path);
  $('picker').close();
}
async function browse(path) {
  try {
    const data = await api('/browse?path='+encodeURIComponent(path));
    directory = data.path;
    $('directory').textContent = directory;
    const list = $('entries');
    list.replaceChildren();
    if (data.parent) list.append(button('↑  상위 폴더',()=>browse(data.parent)));
    for (const item of data.entries) {
      if (item.folder) list.append(button('▸  '+item.name+'/',()=>browse(item.path)));
      else if (field === $('source')) list.append(button('▷  '+item.name,()=>choose(item.path)));
    }
    const videos = await api('/videos?path='+encodeURIComponent(data.path)).catch(()=>({files:[]}));
    if (directory !== data.path) return;
    for (const file of videos.files) {
      list.append(button('MP4 · '+file.name+' · '+size(file.size), () => {
        $('picker').close();
        loadFolder(data.path);
        $('folder').scrollIntoView({block:'center'});
      }));
    }
    list.scrollTop = 0;
    if (!$('picker').open) $('picker').showModal();
  } catch (error) {
    if (path !== root) return browse(root);
    $('error').textContent = error.message;
  }
}
for (const id of ['source','output']) {
  $(id === 'source' ? 'pickSource' : 'pickOutput').onclick = () => {
    field = $(id);
    $('title').textContent = id === 'source' ? '입력 파일 또는 폴더 선택' : '출력 폴더 선택';
    browse(field.value || $('source').value || root || '.');
  };
}
$('select').onclick = () => choose(directory);
$('cancel').onclick = () => $('picker').close();

let currentFolder, listingId = 0, operating = false;
const size = bytes => {
  const unit = Math.min(4, Math.floor(Math.log(Math.max(1,bytes))/Math.log(1024)));
  return (bytes/1024**unit).toLocaleString('ko-KR',{maximumFractionDigits:2})+' '+['B','KiB','MiB','GiB','TiB'][unit];
};
const sumSize = files => size(files.reduce((sum,f)=>sum+f.size,0));

async function loadFolder(path, message='', defaultOutput=false) {
  const id = ++listingId;
  $('message').textContent = message;
  $('move').disabled = true;
  $('selected').textContent = '';
  $('folder').textContent = path;
  $('videos').replaceChildren();
  $('deleted').replaceChildren();
  $('summary').textContent = '';
  $('recovery').hidden = true;
  try {
    const data = await api('/videos?path='+encodeURIComponent(path)+(defaultOutput?'&defaultOutput=1':''));
    if (id !== listingId) return;
    currentFolder = data.folder;
    sessionStorage.setItem('mp4Folder:'+root,currentFolder);
    $('folder').textContent = currentFolder;
    $('summary').textContent = data.files.length+'개 · '+sumSize(data.files);
    const selected = new Set();
    for (const file of data.files) {
      const row = node('label',''), box = document.createElement('input');
      box.type = 'checkbox';
      box.onchange = () => {
        if (box.checked) selected.add(file);
        else selected.delete(file);
        $('move').disabled = !selected.size;
        $('selected').textContent = selected.size+'개 · '+sumSize([...selected]);
      };
      row.append(box,node('span',file.name),node('small',size(file.size)));
      $('videos').append(row);
    }
    if (!data.files.length) $('videos').append(node('p','현재 폴더에 MP4 파일이 없습니다.'));
    $('move').onclick = () => {
      const files = [...selected];
      if (files.length && confirm(data.folder+'\n'+files.map(f=>f.name).join('\n')+
          '\n\n'+files.length+'개 ('+sumSize(files)+')를 OS 휴지통으로 이동할까요?')) {
        changeFiles('/trash', data.folder, files);
      }
    };
    $('recovery').hidden = !data.deleted.length;
    $('trashTitle').textContent = '휴지통 · 복원 기록 '+data.deleted.length+'개';
    for (const file of data.deleted) {
      const row = node('div','');
      row.className = 'row';
      row.append(node('span',file.name),node('small',size(file.size)),
        button('복원',()=>changeFiles('/restore',data.folder,[file])));
      $('deleted').append(row);
    }
  } catch (e) {
    if (id === listingId) $('message').textContent = e.message;
  }
}
async function changeFiles(url, folder, files) {
  if (operating) return;
  operating = true;
  const errors = [];
  $('message').textContent = '처리 중…';
  for (const file of files) {
    try { await api(url, {folder,...file}); }
    catch (e) { errors.push(file.name+' · '+e.message); }
  }
  operating = false;
  const result = url === '/trash' ? '개를 OS 휴지통으로 이동했습니다.' : '개를 복원했습니다.';
  await loadFolder(folder, [(files.length-errors.length)+result,...errors].join('\n'));
  if (url === '/trash') $('recovery').open = true;
}
$('pickFolder').onclick = () => {
  field = $('folder');
  $('title').textContent = 'MP4 관리 폴더 선택';
  browse(currentFolder || root);
};
$('reload').onclick = () => loadFolder(currentFolder || root);
$('inputDir').onclick = () => loadFolder($('source').value || root);
$('outputDir').onclick = () => {
  let path = $('output').value;
  if (path && /\.mp4$/i.test(path)) path = path.slice(0,path.lastIndexOf('/')+1) || '.';
  loadFolder(path || $('source').value || root, '', !path);
};
$('source').onchange = () => $('inputDir').click();
$('output').onchange = () => $('outputDir').click();
refresh();
setInterval(refresh,1000);
