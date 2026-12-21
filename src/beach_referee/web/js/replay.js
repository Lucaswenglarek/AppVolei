// Fase 6 — tocador do replay do lance: câmera lenta, quadro a quadro, marca do contato.
import { api, esc } from './api.js';

const SPEEDS = [1, 0.5, 0.25, 0.1];

export function openReplay(id, title = 'Replay do lance') {
  const dlg = document.createElement('dialog');
  dlg.className = 'replay-dlg';
  dlg.innerHTML = `
    <div class="row"><h2 style="margin:0">${esc(title)}</h2><span class="spacer"></span>
      <button class="small ghost" data-x title="Esc">✕</button></div>
    <div class="replay-stage"><img alt="quadro do replay"><canvas></canvas>
      <div class="replay-msg muted">Carregando...</div></div>
    <input type="range" min="0" value="0" class="replay-seek">
    <div class="row" style="margin-top:8px;gap:6px">
      <button class="small" data-step="-1" title="←">◀</button>
      <button class="small primary" data-play title="Espaço">▶</button>
      <button class="small" data-step="1" title="→">▶|</button>
      <button class="small" data-center title="C">⦿ Contato</button>
      <select class="mini" data-speed style="width:auto">${SPEEDS.map(s => `<option value="${s}" ${s === 0.25 ? 'selected' : ''}>${s === 1 ? 'normal' : s + '×'}</option>`).join('')}</select>
      <span class="spacer"></span>
      <span class="muted small" data-pos></span>
      <a class="btn small" data-dl href="#" download>Baixar vídeo</a>
    </div>
    <p class="help">← → quadro a quadro · Espaço toca/pausa · C vai ao contato · o círculo marca onde o sistema viu o quique.</p>`;
  document.body.appendChild(dlg);
  dlg.showModal();

  const $ = s => dlg.querySelector(s);
  const img = $('img'), cv = $('canvas'), seek = $('.replay-seek');
  let meta = null, i = 0, playing = false, timer = null, closed = false;
  const imgs = [];

  const draw = () => {
    if (!meta) return;
    const im = imgs[i];
    if (im && img.src !== im.src) img.src = im.src; // o 'load' redesenha a marca
    seek.value = i;
    const t = meta.frames[i][3] - meta.frames[meta.center_index][3];
    $('[data-pos]').textContent = `quadro ${i + 1}/${meta.frames.length} · ${t >= 0 ? '+' : ''}${t.toFixed(2)} s ${meta.point ? 'do contato' : 'do momento pedido'}`;
    const w = img.clientWidth, h = img.clientHeight;
    cv.width = w; cv.height = h;
    const g = cv.getContext('2d');
    g.clearRect(0, 0, w, h);
    if (meta.point && Math.abs(i - meta.center_index) <= 4) {
      const s = w / meta.size[0];
      g.globalAlpha = i === meta.center_index ? 1 : 0.45;
      g.strokeStyle = '#ff5d6c'; g.lineWidth = 2.5;
      g.beginPath(); g.arc(meta.point[0] * s, meta.point[1] * s, 16, 0, Math.PI * 2); g.stroke();
    }
  };
  const go = n => { if (meta) { i = Math.max(0, Math.min(meta.frames.length - 1, n)); draw(); } };
  const stop = () => { playing = false; clearTimeout(timer); $('[data-play]').textContent = '▶'; };
  const tick = () => {
    if (!playing || closed) return;
    if (i >= meta.frames.length - 1) { stop(); return; }
    go(i + 1);
    const speed = +$('[data-speed]').value;
    timer = setTimeout(tick, 1000 / (meta.fps || 30) / speed);
  };
  const play = () => {
    if (!meta) return;
    if (playing) { stop(); return; }
    if (i >= meta.frames.length - 1) go(0);
    playing = true; $('[data-play]').textContent = '❚❚'; tick();
  };

  dlg.addEventListener('click', e => {
    if (e.target.closest('[data-x]') || e.target === dlg) dlg.close();
    const st = e.target.closest('[data-step]');
    if (st) { stop(); go(i + +st.dataset.step); }
    if (e.target.closest('[data-play]')) play();
    if (e.target.closest('[data-center]') && meta) { stop(); go(meta.center_index); }
  });
  seek.addEventListener('input', () => { stop(); go(+seek.value); });
  const onKey = e => {
    if (!dlg.open) return;
    if (e.key === 'ArrowRight' || e.key === 'ArrowLeft') { e.preventDefault(); e.stopPropagation(); stop(); go(i + (e.key === 'ArrowRight' ? 1 : -1)); }
    else if (e.key === ' ') { e.preventDefault(); e.stopPropagation(); play(); }
    else if ((e.key === 'c' || e.key === 'C') && meta) { stop(); go(meta.center_index); }
    else if (e.key === 'Enter') e.stopPropagation(); // não confirma a revisão por baixo do replay
  };
  window.addEventListener('keydown', onKey, true);
  dlg.addEventListener('close', () => { closed = true; stop(); window.removeEventListener('keydown', onKey, true); dlg.remove(); });

  const base = `/api/replays/${encodeURIComponent(id)}`;
  $('[data-dl]').href = `${base}/video`;
  const load = async (tries = 0) => {
    if (closed) return;
    let m;
    try { m = await api(base); } catch (e) { $('.replay-msg').textContent = e.message; return; }
    if (!m.ready) {
      $('.replay-msg').textContent = 'Gravando os segundos depois do lance...';
      if (tries < 30) setTimeout(() => load(tries + 1), 700);
      return;
    }
    if (!m.frames || !m.frames.length) { $('.replay-msg').textContent = 'Replay vazio (a câmera estava parada?).'; return; }
    meta = m;
    seek.max = m.frames.length - 1;
    for (let k = 0; k < m.frames.length; k++) { const im = new Image(); im.src = `${base}/frame/${k}`; imgs.push(im); }
    const first = imgs[m.center_index];
    const ready = () => { $('.replay-msg').remove(); go(Math.max(0, m.center_index - Math.round((m.fps || 30) * 1.5))); play(); };
    if (first.complete) ready(); else { first.onload = ready; first.onerror = ready; }
  };
  img.addEventListener('load', () => draw());
  load();
  return dlg;
}
