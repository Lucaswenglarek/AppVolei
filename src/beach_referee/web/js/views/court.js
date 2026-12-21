import { api, attempt, esc, toast } from '../api.js';

const STEPS = [
  ['Canto próximo-esquerdo', 'linha de fundo esquerda × lateral próxima da câmera'],
  ['Canto próximo-direito', 'linha de fundo direita × lateral próxima'],
  ['Canto distante-direito', 'linha de fundo direita × lateral distante'],
  ['Canto distante-esquerdo', 'linha de fundo esquerda × lateral distante'],
  ['Rede – lateral próxima', 'ponto no chão sob a rede, na lateral próxima', true],
  ['Rede – lateral distante', 'ponto no chão sob a rede, na lateral distante', true],
];
const COLORS = ['#ff8a5b', '#ffc857', '#4cd282', '#4fc3f7', '#ffffff', '#ffffff'];

export async function render(el) {
  el.innerHTML = `
    <div class="court-layout">
      <section>
        <div class="video-wrap" style="aspect-ratio:auto"><canvas id="court-canvas" width="1280" height="720"></canvas></div>
        <div class="row" style="margin-top:10px">
          <button id="refresh">↻ Capturar nova imagem</button>
          <button id="undo-pt">↶ Remover último ponto</button>
          <button id="clear" class="ghost">Limpar</button>
          <button id="auto" class="ghost" title="Disponível com a câmera de simulação">Preencher (simulação)</button>
          <span class="spacer"></span>
          <label style="margin:0" class="row"><input type="checkbox" id="test-mode"> Modo teste: clicar para medir</label>
        </div>
        <div id="test-result" class="card small" style="margin-top:10px;display:none"></div>
      </section>
      <section class="card">
        <h1>Configurar quadra</h1>
        <p class="small muted">Com a câmera fixa no tripé, clique na imagem os pontos abaixo, na ordem.
          Arraste um ponto para ajustá-lo. Use a borda <b>externa</b> das linhas.</p>
        <ul class="steps" id="steps"></ul>
        <div class="fields" style="margin-top:12px">
          <div><label>Comprimento (m)</label><input type="number" id="len" value="16" step="0.1" min="1"></div>
          <div><label>Largura (m)</label><input type="number" id="wid" value="8" step="0.1" min="1"></div>
        </div>
        <div class="field" style="margin-top:12px"><label>Nome da configuração</label><input id="cname" value="Quadra principal" maxlength="60"></div>
        <div id="quality" class="small muted"></div>
        <div class="row" style="margin-top:12px"><button class="primary" id="save">Salvar e ativar</button></div>
        <h3 style="margin-top:22px">Configurações salvas</h3>
        <div id="saved" class="small"></div>
        <p class="help" style="margin-top:14px">Refaça a configuração sempre que a câmera mudar de posição ou de zoom.</p>
      </section>
    </div>`;

  const canvas = el.querySelector('#court-canvas');
  const ctx = canvas.getContext('2d');
  const img = new Image();
  let pts = [];
  let overlay = null;
  let dragIdx = -1;
  let testMarker = null;
  let previewTimer = null;

  const loadSnapshot = () => new Promise((resolve) => {
    const i = new Image();
    i.onload = () => { img.src = i.src; canvas.width = i.naturalWidth; canvas.height = i.naturalHeight; resolve(true); };
    i.onerror = () => { toast('Sem imagem da câmera. Verifique a conexão em "Câmera".', true); resolve(false); };
    i.src = '/api/camera/snapshot.jpg?t=' + Date.now();
  });

  const draw = () => {
    ctx.clearRect(0, 0, canvas.width, canvas.height);
    if (img.complete && img.naturalWidth) ctx.drawImage(img, 0, 0, canvas.width, canvas.height);
    else { ctx.fillStyle = '#111'; ctx.fillRect(0, 0, canvas.width, canvas.height); }
    const lw = Math.max(1.5, canvas.width / 700);
    if (overlay) {
      ctx.lineWidth = lw * 0.6; ctx.strokeStyle = 'rgba(255,255,255,0.35)';
      overlay.grid.forEach(seg);
      ctx.lineWidth = lw * 1.4; ctx.strokeStyle = '#00e5ff'; overlay.outline.forEach(seg);
      ctx.strokeStyle = '#ffffff'; ctx.setLineDash([lw * 6, lw * 4]); overlay.net.forEach(seg); ctx.setLineDash([]);
    } else if (pts.length > 1) {
      ctx.lineWidth = lw; ctx.strokeStyle = '#ffc857';
      ctx.beginPath(); pts.slice(0, 4).forEach((p, i) => (i ? ctx.lineTo(...p) : ctx.moveTo(...p))); ctx.stroke();
    }
    pts.forEach((p, i) => {
      const r = Math.max(6, canvas.width / 160);
      ctx.beginPath(); ctx.arc(p[0], p[1], r, 0, Math.PI * 2);
      ctx.fillStyle = COLORS[i]; ctx.fill(); ctx.lineWidth = 2; ctx.strokeStyle = '#000'; ctx.stroke();
      ctx.fillStyle = '#000'; ctx.font = `bold ${Math.round(r * 1.3)}px system-ui`; ctx.textAlign = 'center'; ctx.textBaseline = 'middle';
      ctx.fillText(String(i + 1), p[0], p[1] + 1);
    });
    if (testMarker) {
      const r = Math.max(8, canvas.width / 120);
      ctx.beginPath(); ctx.arc(testMarker.x, testMarker.y, r, 0, Math.PI * 2);
      ctx.lineWidth = 3; ctx.strokeStyle = testMarker.call === 'in' ? '#4cd282' : '#ff5d6c'; ctx.stroke();
    }
  };
  function seg([a, b]) { ctx.beginPath(); ctx.moveTo(a[0], a[1]); ctx.lineTo(b[0], b[1]); ctx.stroke(); }

  const paintSteps = () => {
    el.querySelector('#steps').innerHTML = STEPS.map(([t, d, opt], i) => `
      <li class="${i < pts.length ? 'done' : i === pts.length ? 'current' : ''}">
        <span class="num">${i + 1}</span><span>${t} ${opt ? '<span class="opt">(opcional, melhora a precisão)</span>' : ''}<br><span class="small muted">${d}</span></span>
      </li>`).join('');
  };

  const body = () => ({
    name: el.querySelector('#cname').value.trim() || 'Quadra principal',
    image_size: [canvas.width, canvas.height],
    corners: pts.slice(0, 4),
    net: pts.length === 6 ? pts.slice(4, 6) : null,
    length: Number(el.querySelector('#len').value) || 16,
    width: Number(el.querySelector('#wid').value) || 8,
  });

  const preview = () => {
    clearTimeout(previewTimer);
    if (pts.length < 4) { overlay = null; el.querySelector('#quality').textContent = ''; draw(); return; }
    previewTimer = setTimeout(async () => {
      try {
        const r = await api('/api/court/preview', { method: 'POST', body: body() });
        overlay = r.overlay;
        const e = r.reprojection_error;
        el.querySelector('#quality').innerHTML = pts.length === 6
          ? `Erro de reprojeção: média ${e.mean_px.toFixed(1)} px, máx. ${e.max_px.toFixed(1)} px ${e.max_px > 8 ? '<span style="color:var(--warn)">– revise a marcação</span>' : '<span style="color:var(--ok)">– bom</span>'}`
          : 'Marque também a rede (pontos 5 e 6) para validar e refinar a calibração.';
        const cm = r.camera_model;
        el.querySelector('#quality').innerHTML += cm
          ? `<br>Câmera estimada: altura <b>${cm.height_m} m</b>, a <b>${cm.distance_to_near_sideline_m} m</b> da lateral próxima, campo de visão ${cm.horizontal_fov_deg}°. `
            + (cm.height_m < 2.5 ? '<span style="color:var(--warn)">Câmera baixa: a posição do quique fica menos precisa em profundidade. Se puder, eleve-a (3 m ou mais).</span>' : '<span style="color:var(--ok)">Usada para reconstruir a trajetória em 3D.</span>')
          : '<br><span class="muted">Não foi possível estimar a câmera em 3D (marcação imprecisa ou lente muito distorcida): os contatos usarão só a homografia, com menos precisão.</span>';
      } catch (err) {
        overlay = null;
        el.querySelector('#quality').innerHTML = `<span style="color:var(--bad)">${esc(err.message)}</span>`;
      }
      draw();
    }, 120);
  };

  const toImage = (ev) => {
    const r = canvas.getBoundingClientRect();
    // object-fit: contain -> calcular a área real da imagem dentro do elemento
    const scale = Math.min(r.width / canvas.width, r.height / canvas.height);
    const ox = (r.width - canvas.width * scale) / 2;
    const oy = (r.height - canvas.height * scale) / 2;
    return [(ev.clientX - r.left - ox) / scale, (ev.clientY - r.top - oy) / scale];
  };
  const nearest = (p) => {
    const tol = Math.max(12, canvas.width / 70);
    let best = -1, bd = tol;
    pts.forEach((q, i) => { const d = Math.hypot(q[0] - p[0], q[1] - p[1]); if (d < bd) { bd = d; best = i; } });
    return best;
  };

  canvas.addEventListener('pointerdown', async (ev) => {
    const p = toImage(ev);
    if (el.querySelector('#test-mode').checked) {
      try {
        const r = await api('/api/court/test-point', { method: 'POST', body: { x: p[0], y: p[1], image_size: [canvas.width, canvas.height] } });
        testMarker = { x: p[0], y: p[1], call: r.call };
        const box = el.querySelector('#test-result');
        box.style.display = '';
        box.innerHTML = `Posição na quadra: <b>x = ${r.x.toFixed(2)} m</b>, <b>y = ${r.y.toFixed(2)} m</b> ·
          ${r.side === 'left' ? 'lado esquerdo' : 'lado direito'} ·
          <b style="color:${r.call === 'in' ? 'var(--ok)' : 'var(--bad)'}">${r.call === 'in' ? 'DENTRO' : 'FORA'}</b>
          (${r.distance_to_boundary >= 0 ? 'a ' + r.distance_to_boundary.toFixed(2) + ' m da linha' : Math.abs(r.distance_to_boundary).toFixed(2) + ' m além da linha'})
          ${r.near_line ? ' · <span style="color:var(--warn)">muito próximo da linha: revisão</span>' : ''}
          · resolução local ≈ ${(r.meters_per_pixel * 100).toFixed(1)} cm/px`;
        draw();
      } catch (e) { toast(e.message, true); }
      return;
    }
    const i = nearest(p);
    if (i >= 0) { dragIdx = i; canvas.setPointerCapture(ev.pointerId); return; }
    if (pts.length < 6) { pts.push(p); paintSteps(); preview(); draw(); }
  });
  canvas.addEventListener('pointermove', (ev) => {
    if (dragIdx < 0) return;
    pts[dragIdx] = toImage(ev); overlay = null; draw();
  });
  canvas.addEventListener('pointerup', () => { if (dragIdx >= 0) { dragIdx = -1; preview(); } });

  el.querySelector('#refresh').onclick = async () => { await loadSnapshot(); draw(); };
  el.querySelector('#undo-pt').onclick = () => { pts.pop(); paintSteps(); preview(); draw(); };
  el.querySelector('#clear').onclick = () => { pts = []; overlay = null; testMarker = null; paintSteps(); preview(); draw(); };
  el.querySelector('#len').onchange = preview;
  el.querySelector('#wid').onchange = preview;
  el.querySelector('#auto').onclick = async () => {
    const r = await attempt(() => api('/api/camera/synthetic-corners'));
    if (!r) return;
    const sx = canvas.width / r.image_size[0], sy = canvas.height / r.image_size[1];
    pts = r.corners.map(([x, y]) => [x * sx, y * sy]);
    paintSteps(); preview(); draw();
  };
  el.querySelector('#save').onclick = async () => {
    if (pts.length < 4) return toast('Marque pelo menos os 4 cantos', true);
    const r = await attempt(() => api('/api/court', { method: 'POST', body: body() }), 'Quadra salva e ativada');
    if (r) loadSaved();
  };

  const loadSaved = async () => {
    const r = await api('/api/court');
    const box = el.querySelector('#saved');
    box.innerHTML = r.saved.length ? r.saved.map(c => `
      <div class="row" style="padding:5px 0">
        <span>${esc(c.name)} ${r.active && r.active.name === c.name ? '<span class="tag">ativa</span>' : ''}</span>
        <span class="spacer"></span>
        <button class="small" data-load="${esc(c.name)}">Carregar</button>
        <button class="small ghost danger" data-del="${esc(c.name)}">Excluir</button>
      </div>`).join('') : '<span class="muted">Nenhuma</span>';
    return r;
  };
  el.querySelector('#saved').addEventListener('click', async (e) => {
    const b = e.target.closest('button');
    if (!b) return;
    if (b.dataset.load) {
      const r = await attempt(() => api(`/api/court/${encodeURIComponent(b.dataset.load)}/activate`, { method: 'POST' }), 'Quadra ativada');
      if (r) { applyCalibration(r); loadSaved(); }
    } else if (b.dataset.del && confirm(`Excluir "${b.dataset.del}"?`)) {
      await attempt(() => api(`/api/court/${encodeURIComponent(b.dataset.del)}`, { method: 'DELETE' }));
      loadSaved();
    }
  });

  const applyCalibration = (cal) => {
    const sx = canvas.width / cal.image_size[0], sy = canvas.height / cal.image_size[1];
    pts = [...cal.corners, ...(cal.net || [])].map(([x, y]) => [x * sx, y * sy]);
    el.querySelector('#cname').value = cal.name;
    el.querySelector('#len').value = cal.length;
    el.querySelector('#wid').value = cal.width;
    paintSteps(); preview(); draw();
  };

  paintSteps();
  await loadSnapshot();
  const state = await loadSaved();
  if (state.active) applyCalibration(state.active);
  draw();
  return () => clearTimeout(previewTimer);
}
