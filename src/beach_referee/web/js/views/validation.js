// Fase 5 — Validação: lista de vídeos, anotação quadro a quadro e relatório de precisão.
import { api, attempt, esc, toast } from '../api.js';

const TYPES = {
  serve: { label: 'Saque', key: 'S', color: '#f2c47a' },
  touch: { label: 'Toque', key: 'T', color: '#3fb6d9' },
  ground: { label: 'Quique', key: 'Q', color: '#ff5d6c' },
  rally_end: { label: 'Fim de rali', key: 'F', color: '#4cd282' },
};
const SIDE = { left: 'esquerda', right: 'direita' };
const REASON = { in: 'bola dentro', out: 'bola fora', fault: 'falta (rede, 4 toques...)', other: 'outro' };
const vid = v => `${encodeURIComponent(v.source)}/${encodeURIComponent(v.name)}`;
const pct = x => (x == null ? '—' : `${Math.round(100 * x)}%`);

export async function render(el) {
  const q = new URLSearchParams(location.hash.split('?')[1] || '');
  if (q.get('v')) return renderAnnotate(el, q.get('v'));
  return renderList(el);
}

// ------------------------------------------------------------------ lista
async function renderList(el) {
  el.innerHTML = `
    <section class="card stack">
      <div class="row"><h1 style="margin:0">Validação em vídeo</h1><span class="spacer"></span>
        <label class="btn primary" style="margin:0">Enviar vídeo<input id="up" type="file" accept="video/*,.mp4,.avi,.mov,.mkv" hidden></label>
      </div>
      <p class="muted">Anote um vídeo (o que realmente aconteceu) e gere o <b>relatório de precisão</b>: o sistema roda no vídeo inteiro e é comparado com a sua anotação.
        Vídeos também podem ser copiados direto para a pasta <code id="folder" class="path"></code>. Os clipes gravados na tela Análise aparecem aqui.</p>
      <div id="upbar" class="muted small"></div>
      <div id="list" class="scroll-x"><p class="muted">Carregando...</p></div>
    </section>
    <section class="card stack">
      <h2>Sem vídeo real? Gere um da simulação</h2>
      <p class="muted small">Grava um vídeo da simulação com a anotação exata (gabarito) e a calibração "simulacao". Serve para conhecer a tela e o relatório, e para medir o efeito das perturbações. Não substitui vídeo de quadra real.</p>
      <div class="row">
        <div style="min-width:260px"><label>Perturbação</label><select id="stress">
          <option value="">Nenhuma</option>
          <option value="compression">Ruído + compressão forte</option>
          <option value="lighting">Luz variando (nuvens)</option>
          <option value="glare">Sol de frente (contraluz)</option>
          <option value="motion_blur">Bola borrada pelo movimento</option>
          <option value="shake">Câmera tremendo (vento)</option>
          <option value="distractors">Pessoas e outra bola ao fundo</option>
          <option value="hard_play">Jogadas difíceis</option>
          <option value="low_contrast">Bola quase da cor da areia</option>
          <option value="duplicate_frames">Quadros repetidos</option>
        </select></div>
        <button id="gen" style="align-self:flex-end">Gerar vídeo (~1 min)</button>
        <span id="genmsg" class="muted small" style="align-self:flex-end"></span>
      </div>
    </section>`;
  const list = el.querySelector('#list');
  let timer = null;

  const load = async () => {
    const r = await attempt(() => api('/api/validation/videos'));
    if (!r) return;
    el.querySelector('#folder').textContent = r.folder;
    if (!r.videos.length) { list.innerHTML = '<p class="muted">Nenhum vídeo ainda.</p>'; return; }
    list.innerHTML = `<table><thead><tr><th>Vídeo</th><th>Duração</th><th>Anotação</th><th>Último relatório</th><th></th></tr></thead><tbody>
      ${r.videos.map(v => {
        const rep = v.report;
        return `<tr>
        <td><b>${esc(v.name)}</b><div class="muted small">${v.source === 'clips' ? 'clipe gravado · ' : ''}${v.width}×${v.height} · ${v.fps} fps · ${v.size_mb} MB</div></td>
        <td>${v.duration_s ?? '—'} s</td>
        <td>${v.annotation ? `${v.annotation.events} eventos${v.annotation.source === 'simulacao' ? ' <span class="tag">gabarito</span>' : ''}` : '<span class="muted">—</span>'}</td>
        <td>${rep && rep.rallies != null ? `${rep.rallies_correct}/${rep.rallies} ralis certos · quiques ${pct(rep.bounce_recall)}
           ${rep.auto_wrong ? `<span class="tag" style="color:var(--bad)">${rep.auto_wrong} automático(s) errado(s)</span>` : ''}` : '<span class="muted">—</span>'}</td>
        <td class="row" style="justify-content:flex-end">
          <a class="btn small primary" href="#/validation?v=${vid(v)}">Anotar / relatório</a>
          ${v.source === 'videos' ? `<button class="small ghost danger" data-del="${vid(v)}">Excluir</button>` : ''}
        </td></tr>`;
      }).join('')}</tbody></table>`;
  };

  list.addEventListener('click', async e => {
    const b = e.target.closest('[data-del]');
    if (!b || !confirm('Excluir o vídeo do disco? A anotação e o relatório ficam guardados.')) return;
    if (await attempt(() => api(`/api/validation/videos/${b.dataset.del}`, { method: 'DELETE' }), 'Vídeo excluído')) load();
  });

  el.querySelector('#up').addEventListener('change', async e => {
    const f = e.target.files[0];
    if (!f) return;
    const bar = el.querySelector('#upbar');
    const xhr = new XMLHttpRequest();
    xhr.open('PUT', `/api/validation/videos/upload?filename=${encodeURIComponent(f.name)}`);
    xhr.upload.onprogress = ev => { bar.textContent = `Enviando ${f.name}: ${Math.round(100 * ev.loaded / ev.total)}%`; };
    xhr.onload = () => {
      e.target.value = '';
      if (xhr.status < 300) { bar.textContent = ''; toast('Vídeo enviado'); load(); }
      else { let m = xhr.statusText; try { m = JSON.parse(xhr.responseText).detail; } catch { /* texto */ } bar.textContent = ''; toast(m, true); }
    };
    xhr.onerror = () => { bar.textContent = ''; toast('Falha no envio', true); };
    xhr.send(f);
  });

  const pollGen = async () => {
    const s = await api('/api/validation/synthetic/status').catch(() => null);
    const msg = el.querySelector('#genmsg');
    if (!s || !msg) return;
    msg.textContent = s.state === 'idle' ? '' : s.message;
    el.querySelector('#gen').disabled = s.state === 'running';
    if (s.state === 'running') timer = setTimeout(pollGen, 1500);
    else if (s.state === 'done') load();
  };
  el.querySelector('#gen').addEventListener('click', async () => {
    const stress = el.querySelector('#stress').value;
    if (await attempt(() => api('/api/validation/videos/synthetic', { method: 'POST', body: { stress } }))) pollGen();
  });

  await load();
  pollGen();
  return () => clearTimeout(timer);
}

// ---------------------------------------------------------------- anotação
async function renderAnnotate(el, id) {
  const [source, name] = id.split('/').map(decodeURIComponent);
  const base = `${encodeURIComponent(source)}/${encodeURIComponent(name)}`;
  const info = await attempt(() => api(`/api/validation/videos/${base}`));
  if (!info) { el.innerHTML = '<section class="card"><p>Vídeo não encontrado. <a href="#/validation">Voltar</a></p></section>'; return; }
  const courts = (await api('/api/court').catch(() => ({ saved: [] })));
  let ann = await api(`/api/validation/annotations/${base}`);
  const N = info.frames;
  const fps = info.fps;
  let frame = 0, tool = 'ground', selected = null, playing = false, saveTimer = null, pollTimer = null, dirty = false;
  let court = null, sysMarks = [];

  el.innerHTML = `
    <section class="card stack">
      <div class="row"><a href="#/validation">← Vídeos</a><h2 style="margin:0">${esc(name)}</h2>
        ${ann.source === 'simulacao' ? '<span class="tag">gabarito da simulação</span>' : ''}
        <span class="spacer"></span><span id="saved" class="muted small"></span></div>
      <div class="ann-layout">
        <div>
          <div class="ann-stage" id="stage">
            <img id="img" alt="quadro do vídeo" draggable="false">
            <canvas id="ov"></canvas>
          </div>
          <div class="ann-timeline" id="tl" title="Clique para ir ao quadro"><canvas id="tlc"></canvas></div>
          <div class="row" style="margin-top:8px">
            <button class="small" data-step="-30" title="Shift+←: 10 quadros">−1 s</button>
            <button class="small" data-step="-1" title="←">◀ quadro</button>
            <button class="small" id="play" title="Espaço">▶ Tocar</button>
            <button class="small" data-step="1" title="→">quadro ▶</button>
            <button class="small" data-step="30">+1 s</button>
            <span class="spacer"></span>
            <span id="pos" class="muted" style="font-variant-numeric:tabular-nums"></span>
          </div>
          <input id="seek" type="range" min="0" max="${Math.max(0, N - 1)}" value="0" style="margin-top:8px">
        </div>
        <div class="stack">
          <div>
            <h3>Marcar</h3>
            <div class="ann-tools" id="tools">
              ${Object.entries(TYPES).map(([k, t]) => `<button data-tool="${k}"><span class="sw" style="background:${t.color}"></span>${t.label} <kbd>${t.key}</kbd></button>`).join('')}
            </div>
            <p class="help" id="toolhelp"></p>
            <div id="endbox" class="row" style="display:none">
              <button data-win="left">Ponto da esquerda <kbd>[</kbd></button>
              <button data-win="right">Ponto da direita <kbd>]</kbd></button>
              <select id="reason" style="width:auto">${Object.entries(REASON).map(([k, v]) => `<option value="${k}">${v}</option>`).join('')}</select>
            </div>
          </div>
          <div>
            <div class="row"><h3 style="margin:0">Eventos (<span id="count">0</span>)</h3><span class="spacer"></span>
              <span class="muted small">Del apaga o selecionado</span></div>
            <div class="ann-events" id="events"></div>
          </div>
        </div>
      </div>
      <details class="help"><summary>Como anotar (atalhos)</summary>
        <ul>
          <li><b>←/→</b> um quadro · <b>Shift+←/→</b> 10 quadros · <b>Espaço</b> toca/pausa · arraste a barra para buscar.</li>
          <li><b>Quique (Q)</b>: no PRIMEIRO quadro em que a bola toca a areia, clique no <b>centro da bola</b>. Para bola quicando fora de jogo (aquecimento, devolução), desmarque "em jogo" na lista.</li>
          <li><b>Saque (S)</b> e <b>Toque (T)</b>: no quadro do contato, clique sobre a bola; o lado sai da posição do clique em relação à rede (linha tracejada).</li>
          <li><b>Fim de rali (F)</b>: escolha quem pontuou e o motivo. Faltas sem quique (rede, 4 toques) entram como "falta" e ficam fora da conta de acerto.</li>
          <li>O sistema não vê a anotação enquanto analisa: ela só serve de gabarito. Salva sozinha a cada mudança.</li>
        </ul></details>
    </section>
    <section class="card stack" id="repcard">
      <div class="row"><h2 style="margin:0">Relatório de precisão</h2><span class="spacer"></span>
        <div><label>Calibração da quadra</label><select id="court" style="width:auto">
          <option value="">${courts.active ? `Ativa (${esc(courts.active.name)})` : 'Nenhuma (sem dentro/fora)'}</option>
          ${courts.saved.map(c => `<option value="${esc(c.name)}">${esc(c.name)}</option>`).join('')}
        </select></div>
        <button class="primary" id="run" style="align-self:flex-end">Gerar relatório</button>
        <button class="ghost" id="cancel" style="align-self:flex-end;display:none">Cancelar</button>
      </div>
      <p class="help">A calibração precisa ser da MESMA câmera e enquadramento do vídeo. O relatório roda o sistema inteiro no vídeo (detecção, contatos, arbitragem) — leva cerca de metade a uma vez a duração do vídeo.</p>
      <div id="report"></div>
    </section>`;

  const $ = s => el.querySelector(s);
  const img = $('#img'), ov = $('#ov'), stage = $('#stage');
  if (ann.source === 'simulacao' && courts.saved.some(c => c.name === 'simulacao')) $('#court').value = 'simulacao';

  // ----------------------------------------------------------- quadro
  const W = Math.min(info.width || 1280, 1280);
  const src = n => `/api/validation/videos/${base}/frame/${n}?w=${W}`;
  let loading = false, want = 0;
  const show = n => {
    frame = Math.max(0, Math.min(N - 1, n | 0));
    want = frame;
    $('#seek').value = frame;
    const t = frame / fps;
    $('#pos').textContent = `quadro ${frame} / ${N - 1} · ${Math.floor(t / 60)}:${(t % 60).toFixed(2).padStart(5, '0')}`;
    if (!loading) load();
    draw(); drawTimeline(); renderEvents(false);
  };
  const load = () => {
    loading = true;
    const n = want;
    const im = new Image();
    im.onload = () => { img.src = im.src; loading = false; if (want !== n) load(); else draw(); };
    im.onerror = () => { loading = false; };
    im.src = src(n);
    for (let k = 1; k <= 3 && n + k < N; k++) new Image().src = src(n + k); // pré-carrega os próximos
  };

  // ------------------------------------------------------------ desenho
  const scale = () => (img.naturalWidth ? img.clientWidth / info.width : 1);
  const netU = v => {
    if (court && court.net_line) {
      const [[u1, v1], [u2, v2]] = court.net_line;
      return Math.abs(v2 - v1) < 1e-6 ? (u1 + u2) / 2 : u1 + (u2 - u1) * (v - v1) / (v2 - v1);
    }
    return info.width / 2;
  };
  function draw() {
    const w = img.clientWidth, h = img.clientHeight;
    if (!w) return;
    ov.width = w; ov.height = h;
    const g = ov.getContext('2d');
    const s = scale();
    g.clearRect(0, 0, w, h);
    if (court && court.overlay) {
      g.strokeStyle = 'rgba(255,255,255,.35)'; g.lineWidth = 1;
      for (const [a, b] of court.overlay.outline || []) { g.beginPath(); g.moveTo(a[0] * s, a[1] * s); g.lineTo(b[0] * s, b[1] * s); g.stroke(); }
    }
    // linha que divide os lados
    g.setLineDash([6, 6]); g.strokeStyle = 'rgba(242,196,122,.7)'; g.beginPath();
    if (court && court.net_line) { const [[a, b], [c, d]] = court.net_line; g.moveTo(a * s, b * s); g.lineTo(c * s, d * s); }
    else { g.moveTo(w / 2, 0); g.lineTo(w / 2, h); }
    g.stroke(); g.setLineDash([]);
    // eventos perto deste quadro (esmaecem com a distância)
    for (const e of ann.events) {
      if (e.type !== 'ground' && e.u == null) continue;
      const d = Math.abs(e.frame - frame);
      if (d > 15 || e.u == null) continue;
      g.globalAlpha = d === 0 ? 1 : 0.35;
      g.strokeStyle = TYPES[e.type].color; g.lineWidth = e === selected ? 3 : 2;
      g.beginPath(); g.arc(e.u * s, e.v * s, 11, 0, Math.PI * 2); g.stroke();
      g.beginPath(); g.moveTo(e.u * s - 16, e.v * s); g.lineTo(e.u * s - 6, e.v * s); g.moveTo(e.u * s + 6, e.v * s); g.lineTo(e.u * s + 16, e.v * s); g.stroke();
    }
    // contatos do sistema (último relatório) neste quadro
    for (const m of sysMarks) {
      const d = Math.abs(m.frame - frame);
      if (d > 3 || m.u == null) continue;
      g.globalAlpha = d === 0 ? 1 : 0.4;
      g.strokeStyle = '#ffffff'; g.lineWidth = 1.5;
      g.strokeRect(m.u * s - 9, m.v * s - 9, 18, 18);
    }
    g.globalAlpha = 1;
  }

  const tl = $('#tlc');
  function drawTimeline() {
    const w = $('#tl').clientWidth, h = 46;
    tl.width = w; tl.height = h;
    const g = tl.getContext('2d');
    g.fillStyle = '#0e151d'; g.fillRect(0, 0, w, h);
    const x = f => (f / Math.max(1, N - 1)) * w;
    // ralis anotados (saque → fim) como faixas
    const serves = ann.events.filter(e => e.type === 'serve');
    for (const s of serves) {
      const end = ann.events.find(e => e.type === 'rally_end' && e.frame >= s.frame);
      if (!end) continue;
      g.fillStyle = 'rgba(63,182,217,.15)'; g.fillRect(x(s.frame), 0, Math.max(2, x(end.frame) - x(s.frame)), 26);
    }
    for (const e of ann.events) {
      g.fillStyle = TYPES[e.type].color;
      g.fillRect(x(e.frame) - 1, e.type === 'rally_end' ? 0 : 6, e === selected ? 3 : 2, e.type === 'rally_end' ? 26 : 16);
    }
    if (sysMarks.length) {
      g.fillStyle = '#8fa1b3'; g.font = '10px system-ui'; g.fillText('sistema', 4, 42);
      for (const m of sysMarks) { g.fillStyle = m.kind === 'decision' ? '#4cd282' : '#e8edf2'; g.fillRect(x(m.frame) - 1, 31, 2, m.kind === 'decision' ? 14 : 8); }
    }
    g.fillStyle = '#fff'; g.fillRect(x(frame) - 1, 0, 2, h);
  }
  $('#tl').addEventListener('click', e => {
    const r = $('#tl').getBoundingClientRect();
    show(Math.round(((e.clientX - r.left) / r.width) * (N - 1)));
  });

  // ------------------------------------------------------------- eventos
  const findAt = (type, f) => ann.events.find(e => e.type === type && e.frame === f);
  function renderEvents(full = true) {
    $('#count').textContent = ann.events.length;
    if (!full && $('#events').childElementCount === ann.events.length) {
      for (const row of $('#events').children) row.classList.toggle('here', +row.dataset.f === frame);
      return;
    }
    $('#events').innerHTML = ann.events.map((e, i) => {
      const t = TYPES[e.type];
      let detail = '';
      if (e.type === 'serve' || e.type === 'touch') detail = `<button class="link" data-flip="${i}" title="trocar o lado">${SIDE[e.side]}</button>`;
      if (e.type === 'ground') detail = `<label class="inl"><input type="checkbox" data-rally="${i}" ${e.rally !== false ? 'checked' : ''}> em jogo</label>
        <select data-call="${i}" class="mini"><option value="">dentro/fora: auto</option><option value="in" ${e.call === 'in' ? 'selected' : ''}>dentro</option><option value="out" ${e.call === 'out' ? 'selected' : ''}>fora</option></select>`;
      if (e.type === 'rally_end') detail = `ponto <b>${SIDE[e.winner_side]}</b> · ${REASON[e.reason] || e.reason}`;
      return `<div class="ann-ev ${e === selected ? 'sel' : ''} ${e.frame === frame ? 'here' : ''}" data-i="${i}" data-f="${e.frame}">
        <span class="sw" style="background:${t.color}"></span>
        <span class="f">${e.frame}</span><span class="muted small">${(e.frame / fps).toFixed(2)} s</span>
        <b>${t.label}</b>
        <button class="small ghost danger" data-rm="${i}" title="apagar">✕</button><span class="d">${detail}</span></div>`;
    }).join('') || '<p class="muted small">Nada marcado ainda.</p>';
  }
  $('#events').addEventListener('click', e => {
    const rm = e.target.closest('[data-rm]');
    if (rm) { const ev = ann.events[+rm.dataset.rm]; remove(ev); return; }
    const flip = e.target.closest('[data-flip]');
    if (flip) { const ev = ann.events[+flip.dataset.flip]; ev.side = ev.side === 'left' ? 'right' : 'left'; changed(); return; }
    if (e.target.closest('input,select,label')) return;
    const row = e.target.closest('[data-i]');
    if (row) { selected = ann.events[+row.dataset.i]; show(selected.frame); renderEvents(); }
  });
  $('#events').addEventListener('change', e => {
    const t = e.target;
    if (t.dataset.rally) { ann.events[+t.dataset.rally].rally = t.checked; changed(); }
    if (t.dataset.call !== undefined) { const ev = ann.events[+t.dataset.call]; if (t.value) ev.call = t.value; else delete ev.call; changed(); }
  });

  const sort = () => ann.events.sort((a, b) => a.frame - b.frame || order(a) - order(b));
  const order = e => ({ serve: 0, touch: 1, ground: 2, rally_end: 3 })[e.type];
  function add(ev) {
    const prev = findAt(ev.type, ev.frame);
    if (prev) Object.assign(prev, ev); else ann.events.push(ev);
    selected = prev || ev;
    sort(); changed();
  }
  function remove(ev) {
    ann.events = ann.events.filter(e => e !== ev);
    if (selected === ev) selected = null;
    changed();
  }
  function changed() {
    dirty = true;
    $('#saved').textContent = 'salvando...';
    clearTimeout(saveTimer);
    saveTimer = setTimeout(save, 600);
    renderEvents(); draw(); drawTimeline();
  }
  async function save() {
    try {
      const r = await api(`/api/validation/annotations/${base}`, { method: 'PUT', body: { events: ann.events, annotator: ann.annotator, source: ann.source, created_at: ann.created_at } });
      ann.updated_at = r.updated_at; dirty = false;
      $('#saved').textContent = `salvo ${new Date().toLocaleTimeString('pt-BR')}`;
    } catch (e) { $('#saved').textContent = 'NÃO salvo'; toast(e.message, true); }
  }

  // -------------------------------------------------------------- marcar
  const HELP = {
    serve: 'Clique na bola no quadro do saque. O lado vem da posição em relação à rede.',
    touch: 'Clique na bola no quadro do toque (manchete, levantamento, ataque, bloqueio).',
    ground: 'Clique no CENTRO da bola no primeiro quadro em que ela toca a areia.',
    rally_end: 'Escolha quem pontuou e o motivo. Use o quadro em que o rali termina (normalmente o do quique).',
  };
  function setTool(t) {
    tool = t;
    for (const b of el.querySelectorAll('[data-tool]')) b.classList.toggle('active', b.dataset.tool === t);
    $('#toolhelp').textContent = HELP[t];
    $('#endbox').style.display = t === 'rally_end' ? 'flex' : 'none';
    stage.style.cursor = t === 'rally_end' ? 'default' : 'crosshair';
  }
  $('#tools').addEventListener('click', e => { const b = e.target.closest('[data-tool]'); if (b) setTool(b.dataset.tool); });
  const endRally = side => add({ type: 'rally_end', frame, winner_side: side, reason: $('#reason').value });
  $('#endbox').addEventListener('click', e => { const b = e.target.closest('[data-win]'); if (b) endRally(b.dataset.win); });
  ov.addEventListener('click', e => {
    if (tool === 'rally_end') return;
    const r = ov.getBoundingClientRect(), s = scale();
    const u = (e.clientX - r.left) / s, v = (e.clientY - r.top) / s;
    if (tool === 'ground') {
      add({ type: 'ground', frame, u: +u.toFixed(1), v: +v.toFixed(1), rally: true });
      // sugestão: rali termina neste quique → mostra os botões de fim de rali
      if (!ann.events.some(x => x.type === 'rally_end' && Math.abs(x.frame - frame) < fps)) {
        $('#reason').value = 'in'; $('#endbox').style.display = 'flex';
        $('#toolhelp').textContent = 'Quique marcado. Se o rali terminou aqui, escolha quem pontuou ([ ou ]).';
      }
    } else {
      add({ type: tool, frame, side: u < netU(v) ? 'left' : 'right', u: +u.toFixed(1), v: +v.toFixed(1) });
    }
  });

  // ------------------------------------------------------- reprodução
  async function play() {
    playing = !playing;
    $('#play').textContent = playing ? '❚❚ Pausar' : '▶ Tocar';
    while (playing && frame < N - 1) {
      const t0 = performance.now();
      await new Promise(res => { const im = new Image(); im.onload = im.onerror = res; im.src = src(frame + 1); });
      if (!playing) break;
      show(frame + 1);
      await new Promise(res => setTimeout(res, Math.max(0, 1000 / fps - (performance.now() - t0))));
    }
    playing = false; $('#play').textContent = '▶ Tocar';
  }
  $('#play').addEventListener('click', play);
  el.querySelectorAll('[data-step]').forEach(b => b.addEventListener('click', () => show(frame + +b.dataset.step)));
  $('#seek').addEventListener('input', e => show(+e.target.value));

  const onKey = e => {
    if (e.ctrlKey || e.metaKey || e.altKey) return;
    if (e.target instanceof Element && e.target.closest('input[type=text],input[type=number],select,textarea')) return;
    const k = e.key;
    if (k === 'ArrowRight' || k === 'ArrowLeft') { e.preventDefault(); show(frame + (k === 'ArrowRight' ? 1 : -1) * (e.shiftKey ? 10 : 1)); }
    else if (k === ' ') { e.preventDefault(); play(); }
    else if (k === 'Delete' || k === 'Backspace') { if (selected) { e.preventDefault(); remove(selected); } }
    else if (k === '[' || k === ']') endRally(k === '[' ? 'left' : 'right');
    else {
      const t = Object.entries(TYPES).find(([, v]) => v.key.toLowerCase() === k.toLowerCase());
      if (t) setTool(t[0]);
    }
  };
  document.addEventListener('keydown', onKey);
  const onResize = () => { draw(); drawTimeline(); };
  window.addEventListener('resize', onResize);
  img.addEventListener('load', draw);

  // --------------------------------------------------------- relatório
  const loadCourt = async () => {
    const c = $('#court').value;
    court = (await api(`/api/validation/videos/${base}/court${c ? `?court=${encodeURIComponent(c)}` : ''}`).catch(() => ({ court: null })));
    if (!court.court) court = null;
    draw();
  };
  $('#court').addEventListener('change', loadCourt);

  function renderReport(r) {
    const box = $('#report');
    if (!r || !r.report) { box.innerHTML = '<p class="muted">Ainda não há relatório para este vídeo.</p>'; sysMarks = []; return; }
    const rep = r.report, b = rep.bounces, ra = rep.rallies, s = rep.serves;
    const bad = ra.auto_wrong + ra.false_auto;
    box.innerHTML = `
      <div class="grid cards">
        <div class="card"><div class="muted small">Pontos automáticos ERRADOS</div><div class="stat ${bad ? 'bad' : 'ok'}">${bad}</div><div class="muted small">o número que precisa ser zero</div></div>
        <div class="card"><div class="muted small">Ralis decididos certo</div><div class="stat">${ra.correct}/${ra.decidable}</div><div class="muted small">${ra.auto} automáticos · ${ra.review} revisão · ${ra.missed} sem decisão</div></div>
        <div class="card"><div class="muted small">Quiques achados</div><div class="stat">${b.found}/${b.annotated}</div><div class="muted small">${pct(b.recall)} · ${b.false} contato(s) falso(s)</div></div>
        <div class="card"><div class="muted small">Erro do ponto do quique</div><div class="stat">${b.error_m_p50 != null ? `${Math.round(b.error_m_p50 * 100)} cm` : '—'}</div><div class="muted small">mediana · máx. ${b.error_m_max != null ? Math.round(b.error_m_max * 100) + ' cm' : '—'} · ${b.error_px_p50 ?? '—'} px</div></div>
      </div>
      <dl class="kv" style="margin-top:12px">
        <dt>Dentro/fora certo</dt><dd>${pct(b.call_accuracy)}</dd>
        <dt>Saques reconhecidos</dt><dd>${s.recognized}/${s.annotated}</dd>
        <dt>Bola rastreada nos ralis</dt><dd>${pct(rep.tracking_in_rallies)}</dd>
        <dt>Atraso da decisão</dt><dd>${ra.latency_s_p50 != null ? ra.latency_s_p50 + ' s (mediana)' : '—'}</dd>
        <dt>Faltas sem quique</dt><dd>${ra.faults} (fora do alcance do sistema)</dd>
        <dt>Decisões sem fim de rali</dt><dd>${ra.false}</dd>
        <dt>Processamento</dt><dd>${rep.processing_fps} quadros/s · calibração: ${esc(rep.court || 'nenhuma')}</dd>
      </dl>
      <h3 style="margin-top:14px">Ralis</h3>
      <table><thead><tr><th>Tempo</th><th>Anotação</th><th>Sistema</th><th>Conf.</th><th>Resultado</th></tr></thead><tbody>
        ${rep.rally_rows.map(x => `<tr class="clk" data-goto="${x.frame}"><td>${x.t.toFixed(1)} s</td><td>ponto ${SIDE[x.truth_winner]} (${REASON[x.reason] || x.reason})</td>
          <td>${x.winner ? SIDE[x.winner] : '—'}<div class="muted small">${esc(x.reason_system || '')}</div></td>
          <td>${x.confidence != null ? Math.round(100 * x.confidence) + '%' : '—'}</td>
          <td><span class="tag" style="color:${x.ok ? 'var(--ok)' : x.result && x.result.startsWith('ERRADO') ? 'var(--bad)' : 'var(--muted)'}">${esc(x.result)}</span></td></tr>`).join('')}
        ${rep.false_decisions.map(d => `<tr class="clk" data-goto="${Math.round(d.t * fps)}"><td>${d.t.toFixed(1)} s</td><td class="muted">—</td><td>${esc(d.reason)}</td><td>${Math.round(100 * d.confidence)}%</td>
          <td><span class="tag" style="color:var(--bad)">decisão sem fim de rali${d.auto ? ' (AUTOMÁTICA)' : ''}</span></td></tr>`).join('')}
      </tbody></table>
      ${rep.bounce_rows.some(x => !x.found) || rep.false_contacts.length ? `<h3 style="margin-top:14px">Quiques com problema</h3><ul>
        ${rep.bounce_rows.filter(x => !x.found).map(x => `<li><a href="javascript:void 0" data-goto="${x.frame}">${x.t.toFixed(1)} s</a>: não detectado</li>`).join('')}
        ${rep.false_contacts.map(c => `<li><a href="javascript:void 0" data-goto="${Math.round(c.t * fps)}">${c.t.toFixed(1)} s</a>: contato falso (conf. ${Math.round(100 * c.confidence)}%)</li>`).join('')}</ul>` : ''}
      <p class="row"><a class="btn small" href="/api/validation/report/${base}/markdown">Baixar relatório (.md)</a>
        <span class="muted small">Quadrados brancos na imagem e marcas na faixa "sistema" = o que o sistema detectou.</span></p>
      <p class="help">Números de um vídeo só. Para conclusões, junte vários vídeos e condições (sol, vento, horário, quadras).</p>`;
    sysMarks = r.marks || [];
    drawTimeline(); draw();
  }
  $('#report').addEventListener('click', e => { const g = e.target.closest('[data-goto]'); if (g) { show(+g.dataset.goto); window.scrollTo({ top: 0, behavior: 'smooth' }); } });

  async function pollReport() {
    clearTimeout(pollTimer);
    const r = await api(`/api/validation/report/${base}`).catch(() => null);
    if (!r || !el.isConnected) return;
    const job = r.job;
    const running = job && job.state === 'running';
    $('#run').disabled = running;
    $('#cancel').style.display = running ? '' : 'none';
    if (running) {
      $('#report').innerHTML = `<p>${esc(job.message)} ${Math.round(100 * job.progress)}%</p><div class="bar"><span style="width:${100 * job.progress}%"></span></div>`;
      pollTimer = setTimeout(pollReport, 1000);
      return;
    }
    if (job && job.state === 'error') toast(job.message, true);
    renderReport(r);
  }
  $('#run').addEventListener('click', async () => {
    if (dirty) await save();
    const c = $('#court').value || null;
    if (await attempt(() => api(`/api/validation/report/${base}`, { method: 'POST', body: { court: c } }))) pollReport();
  });
  $('#cancel').addEventListener('click', () => attempt(() => api(`/api/validation/report/${base}/cancel`, { method: 'POST' })));

  setTool('ground');
  renderEvents();
  await loadCourt();
  show(ann.events.length ? ann.events[0].frame : 0);
  pollReport();

  return () => {
    playing = false;
    clearTimeout(pollTimer);
    if (dirty) { clearTimeout(saveTimer); save(); }
    document.removeEventListener('keydown', onKey);
    window.removeEventListener('resize', onResize);
  };
}
