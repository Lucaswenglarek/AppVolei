// Cliente HTTP + canal em tempo real (WebSocket) com reconexão automática.

export async function api(path, { method = 'GET', body } = {}) {
  const opts = { method, headers: {} };
  if (body !== undefined) {
    opts.headers['Content-Type'] = 'application/json';
    opts.body = JSON.stringify(body);
  }
  const res = await fetch(path, opts);
  const ct = res.headers.get('content-type') || '';
  const data = ct.includes('json') ? await res.json() : await res.text();
  if (!res.ok) {
    if (res.status === 401 && data && data.auth) window.dispatchEvent(new Event('auth-required'));
    let msg = res.statusText;
    if (data && data.detail) {
      msg = typeof data.detail === 'string' ? data.detail
        : data.detail.map?.(d => d.msg).join('; ') || JSON.stringify(data.detail);
    }
    throw new Error(msg);
  }
  return data;
}

export const store = {
  match: undefined, // undefined = ainda não carregado; null = sem partida
  camera: null,
  vision: null,
  connected: false,
  scope: 'full', // 'user' = conta; 'match' = entrou com a senha da partida
  owner: false, // a conta criou a partida em andamento
  user: null,
  listeners: new Set(),
  on(fn) { this.listeners.add(fn); return () => this.listeners.delete(fn); },
  emit(kind) { for (const fn of this.listeners) { try { fn(kind, this); } catch (e) { console.error(e); } } },
};

export function startLive() {
  let retry = 500;
  const connect = () => {
    const proto = location.protocol === 'https:' ? 'wss' : 'ws';
    const ws = new WebSocket(`${proto}://${location.host}/api/ws`);
    ws.onopen = () => { retry = 500; store.connected = true; store.emit('connection'); };
    ws.onmessage = (ev) => {
      const msg = JSON.parse(ev.data);
      if (msg.type === 'match') { store.match = msg.match; store.emit('match'); }
      if (msg.type === 'camera') { store.camera = msg.camera; store.emit('camera'); }
      if (msg.type === 'vision') { store.vision = msg.vision; store.emit('vision'); }
    };
    ws.onclose = (ev) => {
      if (ev.code === 4401) { store.connected = false; window.dispatchEvent(new Event('auth-required')); return; }
      store.connected = false; store.emit('connection');
      setTimeout(connect, retry); retry = Math.min(retry * 2, 5000);
    };
  };
  connect();
}

// Liga o vídeo ao vivo só quando a partida usa vídeo.
export const liveVideo = (img) => () => {
  const on = store.match?.video !== false;
  if (on && !img.getAttribute('src')) img.src = '/api/camera/stream.mjpg?overlay=true';
  else if (!on && img.getAttribute('src')) img.removeAttribute('src');
};

export function toast(text, isError = false) {
  const box = document.getElementById('toast');
  const el = document.createElement('div');
  el.className = 'msg' + (isError ? ' error' : '');
  el.textContent = text;
  box.appendChild(el);
  setTimeout(() => el.remove(), isError ? 6000 : 3000);
}

export async function attempt(fn, okMsg) {
  try {
    const r = await fn();
    if (okMsg) toast(okMsg);
    return r;
  } catch (e) {
    toast(e.message || String(e), true);
    return undefined;
  }
}

export function esc(s) {
  return String(s ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
}

export const CAMERA_STATES = {
  connected: ['ok', 'Câmera conectada'],
  connecting: ['warn', 'Conectando...'],
  signal_lost: ['bad', 'Perda de sinal'],
  error: ['bad', 'Erro na câmera'],
  waiting: ['warn', 'Aguardando celular filmar'],
  ended: ['warn', 'Vídeo terminou'],
  disconnected: ['bad', 'Câmera desconectada'],
};

export function cameraLevel(cam) {
  if (!cam) return ['', 'Câmera'];
  // celular escolhido como câmera, mas ninguém filmando: é espera, não defeito
  if (cam.config?.kind === 'phone' && ['waiting', 'connecting', 'error', 'signal_lost'].includes(cam.state)) return ['warn', 'Aguardando celular filmar'];
  const [lvl, label] = CAMERA_STATES[cam.state] || ['', cam.state];
  if (lvl === 'ok' && cam.issues && cam.issues.length) return ['warn', 'Câmera: qualidade baixa'];
  return [lvl, label];
}

// Imagens de lances que já não existem (o registro de contatos guarda só os mais recentes).
// As telas consultam isto para não pedir de novo a cada atualização.
export const missingImages = new Set();
