// Celular como câmera: filma pelo navegador e envia os quadros ao computador.
import { api, attempt, esc, store, toast } from '../api.js';

const MAX_IN_FLIGHT = 10; // quadros enviados e ainda não confirmados: limita o atraso
const SIZES = { 1080: [1920, 1080], 720: [1280, 720], 540: [960, 540] };

export async function render(el) {
  el.innerHTML = `
    <section class="card stack">
      <h1>Celular como câmera</h1>
      <div class="phone-stage stack">
      <div class="row phone-ctl">
        <button class="primary" id="pgo">Começar a filmar</button>
        <label><input type="checkbox" id="prec" checked> Gravar a partida no computador</label>
        <span class="spacer"></span>
        <label>Qualidade <select id="psize">
          <option value="1080">1080p (Wi-Fi muito bom)</option>
          <option value="720" selected>720p</option>
          <option value="540">540p (internet lenta)</option></select></label>
      </div>
      <p id="pstat" class="muted" role="status"></p>
      <div class="phone-cam">
        <video id="pv" playsinline muted autoplay></video>
        <div class="phone-score" id="pscore" hidden></div>
        <div class="phone-hint" id="phint">A imagem da câmera aparece aqui</div>
      </div>
      </div>
      <ul class="help">
        <li>Use o celular <b>deitado</b>, num tripé firme, e ligado na tomada ou num power bank.</li>
        <li>Deixe esta página aberta e a tela ligada: se trocar de aplicativo, a filmagem para.</li>
        <li data-full>Depois de posicionar, marque os cantos em <a href="#/court">Quadra</a> em outro aparelho (sair desta página para a filmagem).</li>
      </ul>
    </section>`;
  const $ = (id) => el.querySelector(id);
  const video = $('#pv');
  const canvas = document.createElement('canvas');
  const ctx = canvas.getContext('2d', { alpha: false });
  let stream = null, ws = null, lock = null, running = false, ready = false, busy = false;
  let inFlight = 0, retry = null, poll = null, session = 0;
  let sent = 0, skipped = 0, bytes = 0, rec = null, note = '';

  const secure = window.isSecureContext && navigator.mediaDevices?.getUserMedia;
  if (!secure) {
    $('#pgo').disabled = true;
    $('#pstat').textContent = 'O navegador só libera a câmera em HTTPS. Abra o painel pelo endereço https://...ts.net do Tailscale.';
  }

  const keepAwake = async () => {
    try { lock = await navigator.wakeLock?.request('screen'); } catch { /* sem suporte: a dica pede a tela ligada */ }
  };

  function connect(mine) {
    const proto = location.protocol === 'https:' ? 'wss' : 'ws';
    const sock = new WebSocket(`${proto}://${location.host}/api/phone/ws`);
    ws = sock;
    sock.binaryType = 'arraybuffer';
    sock.onmessage = async (ev) => {
      if (ws !== sock) return;
      const m = JSON.parse(ev.data);
      if (m.ack) inFlight = Math.max(0, inFlight - m.ack);
      if (m.ready) {
        inFlight = 0; ready = true; note = '';
        if ($('#prec').checked) await startRec();
      }
    };
    sock.onclose = (ev) => {
      if (ws !== sock) return;
      ready = false; inFlight = 0;
      if (!running || mine !== session) return;
      if (ev.code === 4409) { stop('Outro celular assumiu a câmera.', false); return; }
      if (ev.code === 4401) { stop('Sua sessão terminou. Entre de novo.', false); return; }
      note = 'Sem conexão com o computador; tentando de novo...';
      retry = setTimeout(() => connect(mine), 1500);
    };
  }

  const startRec = async () => { rec = await attempt(() => api('/api/phone/recording/start', { method: 'POST' })) || rec; };

  // um quadro por vez: se o celular ou a rede não acompanham, o quadro é pulado, sem fila
  function onFrame(captureMs) {
    if (!running || !ready || !video.videoWidth) return;
    if (busy || inFlight >= MAX_IN_FLIGHT || ws.readyState !== WebSocket.OPEN) { skipped++; return; }
    busy = true;
    const [mw, mh] = SIZES[$('#psize').value];
    const k = Math.min(1, Math.max(mw, mh) / Math.max(video.videoWidth, video.videoHeight));
    const w = Math.round(video.videoWidth * k / 2) * 2, h = Math.round(video.videoHeight * k / 2) * 2;
    if (canvas.width !== w || canvas.height !== h) { canvas.width = w; canvas.height = h; }
    ctx.drawImage(video, 0, 0, w, h);
    const sock = ws;
    canvas.toBlob(async (blob) => {
      try {
        if (!blob) return;
        const jpg = new Uint8Array(await blob.arrayBuffer());
        if (!running || sock !== ws || !ready || sock.readyState !== WebSocket.OPEN) return;
        const msg = new Uint8Array(8 + jpg.length);
        new DataView(msg.buffer).setFloat64(0, captureMs, true);
        msg.set(jpg, 8);
        sock.send(msg);
        inFlight++; sent++; bytes += msg.length;
      } finally { busy = false; }
    }, 'image/jpeg', 0.75);
  }

  function loop(mine) {
    if (!running || mine !== session) return;
    if (video.requestVideoFrameCallback) {
      video.requestVideoFrameCallback((now, meta) => { onFrame(meta.captureTime ?? now); loop(mine); });
    } else {
      let last = -1;
      const tick = (now) => {
        if (!running || mine !== session) return;
        if (video.currentTime !== last) { last = video.currentTime; onFrame(now); }
        requestAnimationFrame(tick);
      };
      requestAnimationFrame(tick);
    }
  }

  async function start() {
    const btn = $('#pgo');
    btn.disabled = true;
    const [w, h] = SIZES[$('#psize').value];
    try {
      const got = await navigator.mediaDevices.getUserMedia({
        audio: false,
        video: { facingMode: { ideal: 'environment' }, width: { ideal: w }, height: { ideal: h }, frameRate: { ideal: 30 } },
      });
      if (!el.contains(video) || !document.body.contains(el) || closed) { got.getTracks().forEach(t => t.stop()); return; }
      stream = got;
    } catch (e) {
      toast(e.name === 'NotAllowedError' ? 'Permita o uso da câmera nas configurações do navegador'
        : e.name === 'NotFoundError' ? 'Nenhuma câmera encontrada neste aparelho' : `Câmera indisponível: ${e.message}`, true);
      return;
    } finally { btn.disabled = false; }
    session++; running = true; note = 'Conectando ao computador...';
    video.srcObject = stream;
    await video.play().catch(() => {});
    stream.getVideoTracks()[0].addEventListener('ended', () => stop('A câmera foi interrompida pelo aparelho.'));
    btn.textContent = 'Parar de filmar';
    btn.classList.remove('primary');
    $('#psize').disabled = true;
    document.body.classList.add('filming');
    keepAwake();
    connect(session);
    loop(session);
    sent = skipped = bytes = 0;
    poll = setInterval(paintStats, 1000);
  }

  function stop(message = '', stopRec = true) {
    if (!running) return;
    running = false; ready = false; busy = false; session++;
    document.body.classList.remove('filming');
    clearInterval(poll); clearTimeout(retry);
    const sock = ws; ws = null;
    sock?.close();
    stream?.getTracks().forEach(t => t.stop());
    stream = null; video.srcObject = null;
    lock?.release().catch(() => {}); lock = null;
    const wasRec = rec?.active;
    rec = null;
    if (stopRec && wasRec) {
      attempt(() => api('/api/phone/recording/stop', { method: 'POST' }))
        .then(r => { if (r) toast(r.error ? `Gravação com erro: ${r.error}` : 'Vídeo salvo em Minhas partidas de quem criou', !!r.error); });
    }
    $('#pgo').textContent = 'Começar a filmar';
    $('#pgo').classList.add('primary');
    $('#psize').disabled = false;
    $('#phint').hidden = false;
    $('#phint').textContent = 'A imagem da câmera aparece aqui';
    $('#pstat').textContent = message;
    if (message) toast(message, true);
  }

  let n = 0;
  async function paintStats() {
    const portrait = video.videoHeight > video.videoWidth;
    $('#phint').hidden = !portrait;
    if (portrait) $('#phint').textContent = 'Deite o celular para pegar a quadra inteira';
    if (++n % 3 === 0 && rec?.active) rec = await api('/api/phone/recording').catch(() => rec);
    if (!running) return;
    const recTxt = rec?.error ? `gravação parou: ${rec.error}` : rec?.active ? `● gravando ${fmt(rec.seconds)}` : 'sem gravação';
    $('#pstat').textContent = note || `Enviando ${video.videoWidth}×${video.videoHeight} · ${sent} quadros/s · ${(bytes * 8 / 1e6).toFixed(0)} Mbps`
      + `${skipped > 5 ? ` · ${skipped} pulados (rede ou celular lento)` : ''} · ${recTxt}`;
    sent = skipped = bytes = 0;
  }
  const fmt = (s) => `${Math.floor(s / 60)}:${String(Math.floor(s % 60)).padStart(2, '0')}`;

  const paintScore = () => {
    const m = store.match;
    const box = $('#pscore');
    box.hidden = !m;
    if (m) box.innerHTML = `${esc(m.team_a)} <b>${m.score.A}</b> × <b>${m.score.B}</b> ${esc(m.team_b)}`;
  };
  paintScore();
  let matchId = store.match?.id;
  const off = store.on(async (k) => {
    if (k !== 'match') return;
    paintScore();
    if (store.match?.id === matchId) return;
    matchId = store.match?.id;
    // começou outra partida com o celular filmando: o vídeo dela é outro arquivo
    if (running && ready && matchId && $('#prec').checked) await startRec();
  });

  $('#pgo').addEventListener('click', () => (running ? stop() : start()));
  $('#prec').addEventListener('change', async (e) => {
    if (!running || !ready) return;
    if (e.target.checked) await startRec();
    else rec = await attempt(() => api('/api/phone/recording/stop', { method: 'POST' }), 'Gravação salva') || rec;
  });
  const onVisible = () => { if (running && document.visibilityState === 'visible') { keepAwake(); video.play().catch(() => {}); } };
  document.addEventListener('visibilitychange', onVisible);

  let closed = false;
  return () => { closed = true; stop(); off(); document.removeEventListener('visibilitychange', onVisible); };
}
