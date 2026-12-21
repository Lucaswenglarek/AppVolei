import { api, attempt, esc, store, cameraLevel } from '../api.js';

const HELP = {
  usb: { label: 'Índice da câmera', ph: '0', help: 'Webcam USB ou placa de captura HDMI. 0 = primeira câmera, 1 = segunda...' },
  ip: { label: 'URL do vídeo', ph: 'http://192.168.0.20:8080/video', help: 'Câmera IP (MJPEG/HTTP) ou celular com app de câmera IP (ex.: "IP Webcam" no Android). O celular é apenas uma opção.' },
  phone: { label: 'Fonte', ph: '(não se aplica)', help: 'No celular, abra o painel, entre na página Celular e toque em Começar a filmar. A câmera é trocada sozinha.' },
  rtsp: { label: 'Endereço RTSP', ph: 'rtsp://usuario:senha@192.168.0.50:554/stream1', help: 'Câmeras de segurança/IP. Consulte o manual do fabricante para o caminho do stream principal.' },
  file: { label: 'Caminho do arquivo', ph: 'C:\\videos\\partida.mp4', help: 'Vídeo gravado (no computador onde o servidor roda). Útil para testes e análise posterior.' },
  synthetic: { label: 'Fonte', ph: '(não se aplica)', help: 'Cena simulada de quadra com bola. Permite testar tudo sem câmera, inclusive no ambiente Cloud.' },
};

export async function render(el) {
  const [kinds, settings] = await Promise.all([api('/api/camera/kinds'), api('/api/settings')]);
  const cfg = settings.camera || {};
  el.innerHTML = `
    <div class="grid two">
      <section class="card">
        <h1>Configurar câmera</h1>
        <form id="cam-form">
          <div class="field"><label>Tipo de câmera</label>
            <select name="kind">${kinds.map(k => `<option value="${k.kind}">${esc(k.label)}</option>`).join('')}</select></div>
          <div class="field"><label id="src-label">Fonte</label><input name="source" autocomplete="off">
            <div class="help" id="src-help"></div></div>
          <div class="fields">
            <div><label>Resolução</label><select name="res">
              <option value="1920x1080">1920×1080 (recomendado)</option>
              <option value="1280x720">1280×720</option>
              <option value="3840x2160">3840×2160 (4K)</option></select></div>
            <div><label>Quadros por segundo</label><select name="fps">
              <option value="60">60 fps (preferencial)</option><option value="30">30 fps</option></select></div>
          </div>
          <div class="field" style="margin-top:12px"><label>Nome (opcional)</label><input name="name" maxlength="60" placeholder="Ex.: Câmera lateral quadra 1"></div>
          <div class="field" id="loop-field"><label><input type="checkbox" name="loop" checked> Repetir o vídeo ao terminar</label></div>
          <div class="row">
            <button class="primary" type="submit">Conectar</button>
            <button type="button" id="disconnect">Desconectar</button>
          </div>
          <p class="help">Para câmeras USB/RTSP a resolução e o FPS são pedidos à câmera; o valor real aparece no status ao lado.</p>
        </form>
      </section>
      <section class="card">
        <div class="row"><h2 style="margin:0">Status</h2><span class="spacer"></span><span class="pill" id="st-pill"><i class="dot"></i><span></span></span></div>
        <dl class="kv" id="st" style="margin-top:12px"></dl>
        <ul class="issues" id="issues"></ul>
      </section>
    </div>
    <section style="margin-top:16px">
      <div class="video-wrap"><img id="live" alt="Vídeo ao vivo" src="/api/camera/stream.mjpg?overlay=false"></div>
    </section>`;

  const form = el.querySelector('#cam-form');
  form.kind.value = cfg.kind || 'synthetic';
  form.source.value = cfg.source || '';
  form.res.value = `${cfg.width || 1920}x${cfg.height || 1080}`;
  if (!form.res.value) form.res.value = '1920x1080';
  form.fps.value = String(Math.round(cfg.fps || 60)) === '30' ? '30' : '60';
  form.name.value = cfg.name || '';
  form.loop.checked = cfg.loop !== false;

  const syncKind = () => {
    const h = HELP[form.kind.value] || HELP.synthetic;
    el.querySelector('#src-label').textContent = h.label;
    el.querySelector('#src-help').textContent = h.help;
    form.source.placeholder = h.ph;
    form.source.disabled = ['synthetic', 'phone'].includes(form.kind.value);
    el.querySelector('#loop-field').style.display = form.kind.value === 'file' ? '' : 'none';
  };
  form.kind.addEventListener('change', syncKind);
  syncKind();

  form.addEventListener('submit', async (e) => {
    e.preventDefault();
    const [w, h] = form.res.value.split('x').map(Number);
    const body = {
      kind: form.kind.value, source: form.source.value.trim(), width: w, height: h,
      fps: Number(form.fps.value), loop: form.loop.checked, name: form.name.value.trim(),
    };
    const r = await attempt(() => api('/api/camera/connect', { method: 'POST', body }), 'Conectando à câmera...');
    if (r) { store.camera = r; store.emit('camera'); }
  });
  el.querySelector('#disconnect').addEventListener('click', async () => {
    const r = await attempt(() => api('/api/camera/disconnect', { method: 'POST' }), 'Câmera desconectada');
    if (r) { store.camera = r; store.emit('camera'); }
  });

  const paint = () => {
    const c = store.camera;
    if (!c) return;
    const [lvl, label] = cameraLevel(c);
    const pill = el.querySelector('#st-pill');
    pill.className = 'pill ' + lvl; pill.querySelector('span').textContent = label;
    el.querySelector('#st').innerHTML = `
      <dt>Mensagem</dt><dd>${esc(c.message)}</dd>
      <dt>Fonte</dt><dd>${esc(c.description || '—')}</dd>
      <dt>Resolução real</dt><dd>${c.resolution ? c.resolution.join(' × ') : '—'}</dd>
      <dt>FPS medido</dt><dd>${c.fps || '—'}</dd>
      <dt>Quadros recebidos</dt><dd>${c.frames}</dd>
      <dt>Último quadro</dt><dd>${c.last_frame_age != null ? (c.last_frame_age * 1000).toFixed(0) + ' ms atrás' : '—'}</dd>
      <dt>Brilho / nitidez</dt><dd>${c.quality ? `${c.quality.brightness} / ${c.quality.sharpness}` : '—'}</dd>
      <dt>Reconexões</dt><dd>${c.reconnects}</dd>`;
    el.querySelector('#issues').innerHTML = (c.issues || []).map(i => `<li>${esc(i)}</li>`).join('');
  };
  paint();
  const off = store.on(k => { if (k === 'camera') paint(); });
  return () => { off(); el.querySelector('#live').src = ''; };
}
