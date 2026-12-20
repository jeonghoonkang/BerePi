(() => {
  let term, fit, token, timer, tick, elapsedStart, sending = false, input = '';
  const allowed = location.protocol === 'https:' || ['localhost','127.0.0.1'].includes(location.hostname);
  const fields = ['sshIP','sshPort','sshUser'];
  function updateLinks() {
    const params = new URLSearchParams({
      ip:$('sshIP').value.trim(), port:$('sshPort').value, user:$('sshUser').value.trim()
    });
    $('secureSSH').href = 'https://'+location.host+location.pathname+'#ssh?'+params;
    $('localSSH').href = 'http://127.0.0.1:'+(location.port || '80')+'/#ssh?'+params;
  }
  function showSSH(enabled) {
    $('sshPanel').hidden = !enabled;
    $('videoPanel').hidden = enabled;
    $('videoTab').setAttribute('aria-pressed', String(!enabled));
    $('sshTab').setAttribute('aria-pressed', String(enabled));
    if (!enabled) return;
    if (!term) {
      term = new Terminal({
        cursorBlink:true, fontSize:14, fontFamily:'Menlo, Consolas, monospace',
        theme:{background:'#141929', foreground:'#e5ebff', cursor:'#a49aff'},
        scrollback:2500, allowProposedApi:false
      });
      fit = new FitAddon.FitAddon();
      term.loadAddon(fit);
      term.open($('terminal'));
      term.writeln('BerePi  /  SSH');
      term.writeln('IP 주소와 사용자명을 입력하고 SSH 연결을 누르세요.');
      term.onData(data => {
        if (!token) return;
        input += data;
        if (!sending) exchange();
      });
      new ResizeObserver(() => {
        if (!$('sshPanel').hidden) fit.fit();
      }).observe($('terminal'));
    }
    fit.fit();
    if (token) term.focus();
    else $('sshIP').focus();
  }
  $('videoTab').onclick = () => showSSH(false);
  $('sshTab').onclick = () => showSSH(true);
  if (!allowed) {
    $('sshMessage').textContent = location.origin+'은 외부 HTTP 주소입니다. SSH 비밀번호를 보호하기 위해 연결을 차단했습니다.';
    $('sshHelp').hidden = false;
    updateLinks();
    $('sshForm').addEventListener('input',updateLinks);
    $('sshOpen').disabled = true;
  }
  function state(active) {
    for (const field of fields) $(field).disabled = active;
    $('sshOpen').disabled = active || !allowed;
    $('sshClose').disabled = !token;
  }
  function updateClock() {
    $('sshElapsed').textContent = duration((performance.now()-elapsedStart)/1000);
  }
  function finish(message, notify=true) {
    const old = token;
    token = null;
    input = '';
    clearTimeout(timer);
    clearInterval(tick);
    updateClock();
    $('sshStatus').textContent = message ? '연결 오류' : '세션 종료';
    $('sshMessage').textContent = message;
    state(false);
    if (notify && old) api('/ssh/close',{token:old}).catch(()=>{});
  }
  async function exchange() {
    if (!token || sending) return;
    const current = token;
    clearTimeout(timer);
    sending = true;
    try {
      let length = Math.min(4096,input.length);
      if (length < input.length && /[\uD800-\uDBFF]/.test(input[length-1])) length--;
      const chunk = input.slice(0,length);
      input = input.slice(length);
      const result = await api('/ssh/exchange',{token, input:chunk, rows:term.rows, cols:term.cols});
      if (current !== token) return;
      if (result.output) term.write(Uint8Array.from(atob(result.output),c=>c.charCodeAt(0)));
      if (result.closed) finish(result.error || '',false);
      else timer = setTimeout(exchange, input ? 0 : result.output || chunk ? 40 : 180);
    } catch (error) {
      if (current === token) finish(error.message);
    } finally {
      sending = false;
      if (token && current !== token) exchange();
    }
  }
  $('sshForm').onsubmit = async event => {
    event.preventDefault();
    if (token || !allowed) return;
    state(true);
    $('sshMessage').textContent = '';
    $('sshStatus').textContent = '연결 요청 중';
    const ip = $('sshIP').value.trim(), user = $('sshUser').value.trim();
    try {
      const session = await api('/ssh/open',{ip,user,port:Number($('sshPort').value),rows:term.rows,cols:term.cols});
      token = session.token;
      state(true);
      term.reset();
      term.clear();
      term.focus();
      $('sshStatus').textContent = user+'@'+ip;
      $('sshStart').textContent = startTime(session.started);
      elapsedStart = performance.now();
      updateClock();
      tick = setInterval(updateClock,1000);
      exchange();
    } catch (error) {
      $('sshStatus').textContent = '연결 실패';
      $('sshMessage').textContent = error.message;
      state(false);
    }
  };
  $('sshClose').onclick = () => finish('');
  // Only prefill the form. An explicit click is required to open a session.
  if (location.hash === '#ssh' || location.hash.startsWith('#ssh?')) {
    const params = new URLSearchParams(location.hash.slice(5));
    $('sshIP').value = params.get('ip') || '';
    $('sshPort').value = params.get('port') || '22';
    $('sshUser').value = params.get('user') || '';
    if (!allowed) updateLinks();
    showSSH(true);
  }
  window.addEventListener('pagehide', () => {
    if (token) {
      navigator.sendBeacon('/ssh/close',new Blob([JSON.stringify({token})],{type:'application/json'}));
      finish('',false);
    }
  });
})();
