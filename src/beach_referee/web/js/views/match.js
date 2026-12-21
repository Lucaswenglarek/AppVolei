import { api, attempt, esc, liveVideo, store, cameraLevel, missingImages } from '../api.js';
import { openReplay } from '../replay.js';

const SIDE_LABEL = { left: 'Lado esquerdo', right: 'Lado direito' };
// nomes dos fatores que reduzem a confiança, em linguagem de quadra
const FACTOR = {
  'lado-da-queda': 'bola caiu perto da rede', 'lado-do-toque': 'toque colado na rede',
  'saque-x-placar': 'saque do lado que o placar não espera', 'sem-camera-3d': 'quadra sem câmera 3D',
  'toque-nao-visto': 'pode ter havido toque não visto', 'perto-da-linha': 'bola colada na linha',
};

export async function render(el) {
  if (store.match === undefined) store.match = await api('/api/match');
  el.innerHTML = `
    <div class="match-layout">
      <section data-video>
        <div class="video-wrap">
          <img id="live" alt="Vídeo ao vivo">
          <div class="video-badge">
            <span class="pill" id="v-cam"><i class="dot"></i><span>Câmera</span></span>
            <span class="pill" id="v-proc" title="Estado da análise e do rali"><i class="dot"></i><span>Análise</span></span>
          </div>
        </div>
        <div class="card" style="margin-top:16px">
          <div class="row"><h2 style="margin:0">Revisões pendentes</h2><em class="nav-badge" id="rev-count" hidden></em><span class="spacer"></span>
            <span class="small muted row" style="gap:6px" id="rev-hint"></span></div>
          <div id="reviews" class="small muted" style="margin-top:8px"></div>
        </div>
        <div class="card" style="margin-top:16px">
          <div class="row"><h2 style="margin:0">Arbitragem automática</h2><span class="spacer"></span>
            <select id="ref-mode" ${store.scope === 'full' ? '' : 'disabled'} style="width:auto">
              <option value="off">Desligada (só mostra)</option>
              <option value="assist">Assistida (operador confirma)</option>
              <option value="auto">Automática (revisão só se houver dúvida)</option>
            </select></div>
          <p class="small muted" id="ref-help" style="margin:6px 0"></p>
          <div class="row" style="gap:8px">
            <span id="ref-state" class="pill"><i class="dot"></i><span>—</span></span>
            <span class="spacer"></span>
            <button class="small" id="rally-start" title="Use quando o saque não for reconhecido">▶ Rali começou</button>
            <button class="small ghost" id="rally-end">■ Encerrar rali</button>
            <button class="small" id="replay-now" title="Salva e mostra os últimos segundos">⟲ Replay agora</button>
          </div>
          <div id="ref-last" class="small" style="margin-top:8px"></div>
          <ul id="ref-log" class="small muted" style="margin:8px 0 0;padding-left:18px"></ul>
        </div>
      </section>
      <section><div id="board"></div>
        <div class="card" id="access" data-own style="margin-top:16px" hidden>
          <h2>Acesso a esta partida</h2>
          <p class="small muted" id="acc-txt"></p>
          <form class="row" id="acc-form">
            <input name="password" type="text" autocomplete="off" autocapitalize="off" spellcheck="false" minlength="6" placeholder="Senha da partida" aria-label="Senha da partida" required style="flex:1;min-width:140px">
            <button class="primary" type="submit">Salvar</button>
            <button type="button" class="ghost danger" id="acc-del">Remover</button>
          </form>
        </div></section>
    </div>`;

  const board = el.querySelector('#board');
  const live = liveVideo(el.querySelector('#live'));

  // senha da partida: outros celulares entram só nesta partida, para filmar ou acompanhar
  const paintAccess = (r) => {
    if (!r) return;
    el.querySelector('#access').hidden = !store.match;
    el.querySelector('#acc-del').hidden = !r.enabled;
    el.querySelector('#acc-txt').textContent = r.enabled
      ? `ID da partida: ${r.code}. Com o ID e a senha, outros celulares filmam ou assistem só esta partida. Salvar outra senha tira quem já entrou.`
      : 'Crie uma senha para outros celulares filmarem ou assistirem só esta partida, sem a senha do painel.';
  };
  const setAccess = async (password, msg) => {
    const r = await attempt(() => api('/api/auth/match', { method: 'PUT', body: { password } }), msg);
    if (r) { el.querySelector('#acc-form').reset(); paintAccess(r); }
  };
  if (store.scope === 'full' || store.owner) {
    api('/api/auth/match').then(paintAccess).catch(() => {});
    el.querySelector('#acc-form').addEventListener('submit', (e) => { e.preventDefault(); setAccess(e.target.password.value, 'Senha da partida definida'); });
    el.querySelector('#acc-del').addEventListener('click', () => setAccess('', 'Senha da partida removida'));
  }

  const paint = () => {
    live();
    const m = store.match;
    if (!m) {
      board.innerHTML = `<div class="card"><h2>Nenhuma partida em andamento</h2>
        <p class="muted">Inicie uma partida na tela inicial.</p><a class="btn primary" href="#/">Ir para o início</a></div>`;
      el.querySelector('#reviews').textContent = '—';
      return;
    }
    const finished = m.status === 'finished';
    const paused = m.status === 'paused';
    const leftTeam = m.sides.A === 'left' ? 'A' : 'B';
    const rightTeam = leftTeam === 'A' ? 'B' : 'A';
    const name = t => (t === 'A' ? m.team_a : m.team_b);
    const teamPanel = t => `
      <div class="team ${t} ${m.server === t ? 'serving' : ''}">
        <span class="side">${SIDE_LABEL[m.sides[t]]}</span>
        <span class="serve" title="Saque"><span class="ball" style="display:inline-block"></span></span>
        <div class="name" title="${esc(name(t))}">${esc(name(t))}</div>
        <div class="score">${m.score[t]}</div>
        <div class="sets">Sets: <b>${m.sets_won[t]}</b></div>
        <button class="plus" data-team="${t}" ${finished || paused ? 'disabled' : ''}>+1 ponto</button>
      </div>`;
    const setsTxt = m.sets.map(s => `${s.a}–${s.b}`).join(' · ');

    let banner = '';
    if (m.winner) banner = `<div class="banner win">Vitória de ${esc(name(m.winner))} (${m.sets_won.A}–${m.sets_won.B})</div>`;
    else if (finished) banner = `<div class="banner win">Partida encerrada pelo operador</div>`;
    else if (paused) banner = `<div class="banner paused">Partida pausada</div>`;
    else if (m.set_just_ended) banner = `<div class="banner info">Fim do set ${m.current_set - 1}. Início do set ${m.current_set}.</div>`;
    else if (m.side_switch_now) banner = `<div class="banner warn">Trocar de lado!</div>`;
    else if (m.match_point) banner = `<div class="banner info">Match point: ${esc(name(m.set_point))}</div>`;
    else if (m.set_point) banner = `<div class="banner info">Set point: ${esc(name(m.set_point))}</div>`;

    const pts = m.points.slice().reverse().slice(0, 40);
    const SRC = { manual: 'manual', auto: 'automático', review: 'revisão' };
    const list = pts.map(p => {
      const meta = [p.set ? `Set ${p.set}` : '', SRC[p.source] || 'revisão',
        p.confidence != null ? `${Math.round(p.confidence * 100)}%` : '',
        p.original_team ? 'corrigido' : '', p.voided ? 'anulado' : ''].filter(Boolean).join(' · ');
      return `<li class="pt ${p.applied ? '' : 'void'}">
        <span class="tag ${p.team}" title="${esc(name(p.team))}">${esc(name(p.team))}</span>
        <span class="score-mini">${p.score_after ? p.score_after.join('–') : '—'}</span>
        <span class="small muted pt-meta" title="${esc(p.reason || meta)}">${meta}</span>
        <span class="pt-acts">
          ${p.evidence && p.evidence.replay_id ? `<button class="small ghost icon" data-replay="${esc(p.evidence.replay_id)}" title="Ver o replay do lance">▶</button>` : ''}
          ${p.voided
            ? `<button class="small ghost" data-restore="${p.id}" data-team="${p.team}" title="Restaurar o ponto">Restaurar</button>`
            : `<button class="small ghost icon" data-swap="${p.id}" data-team="${p.team === 'A' ? 'B' : 'A'}" title="Corrigir: dar o ponto a ${esc(name(p.team === 'A' ? 'B' : 'A'))}">⇄</button>
               <button class="small ghost icon danger" data-void="${p.id}" title="Anular o ponto">✕</button>`}
        </span></li>`;
    }).join('');

    board.innerHTML = `
      <div class="scoreboard">
        ${teamPanel(leftTeam)}
        <div class="center-col">
          <span class="set-label">Set</span><span class="set-num">${m.current_set}</span>
          <span class="set-history">${setsTxt}</span>
        </div>
        ${teamPanel(rightTeam)}
      </div>
      ${banner}
      <div class="controls">
        <button id="undo" ${m.points.length ? '' : 'disabled'}>↶ Desfazer último</button>
        <button id="swap" ${finished ? 'disabled' : ''}>⇄ Trocar lados</button>
        ${paused ? '<button id="resume" class="primary">▶ Retomar</button>' : `<button id="pause" ${finished ? 'disabled' : ''}>❚❚ Pausar</button>`}
        <button id="end" data-own class="danger" ${finished ? 'disabled' : ''}>■ Encerrar</button>
        <button id="reset" data-own class="ghost">Reiniciar</button>
        <button id="video" data-own class="ghost" ${finished ? 'disabled' : ''}>${m.video ? 'Usar só placar' : 'Usar vídeo'}</button>
        <button id="close" data-own class="ghost">Sair</button>
      </div>
      <p class="small muted" style="margin-top:10px"><span class="kbd">←</span> <span class="kbd">→</span> ponto do lado ·
        <span class="kbd">Z</span> desfazer · <span class="kbd">?</span> todos os atalhos</p>
      <div class="card" style="margin-top:12px">
        <div class="row"><h2 style="margin:0">Histórico de pontos</h2><span class="spacer"></span>
          <a class="small" data-own href="/api/matches/${encodeURIComponent(m.id)}/report.csv">Exportar CSV</a></div>
        <ul class="points">${list || '<li class="empty">Nenhum ponto ainda. Use +1 ponto ou as setas ← →.</li>'}</ul>
      </div>`;

    const reviews = el.querySelector('#reviews');
    const nrev = m.pending_reviews.length;
    el.querySelector('#rev-count').textContent = nrev ? String(nrev) : '';
    el.querySelector('#rev-count').hidden = !nrev;
    el.querySelector('#rev-hint').innerHTML = !nrev ? ''
      : (finished ? '<span>Partida encerrada: estes lances não mudam mais o placar.</span> '
        : '<span class="kbd">Enter</span> confirma a sugestão do primeiro · ')
        + '<button class="small ghost" id="rev-discard">Descartar todas</button>';
    reviews.innerHTML = nrev
      ? m.pending_reviews.slice(0, 6).map((r, i) => {
          const ev = r.evidence || {};
          const sug = r.suggested_team;
          const call = ev.call === 'in' ? 'dentro' : ev.call === 'out' ? 'fora' : null;
          const dist = ev.distance_to_boundary != null ? ` (${Math.abs(ev.distance_to_boundary * 100).toFixed(0)} cm da linha)` : '';
          const facts = ev.factors && Object.keys(ev.factors).length
            ? Object.keys(ev.factors).map(k => `<span class="tag">${esc(FACTOR[k] || k)}</span>`).join(' ') : '';
          const conf = r.confidence != null ? Math.round(r.confidence * 100) : null;
          return `<div class="rev ${i === 0 ? 'first' : ''}">
            <div class="rev-media">
              ${ev.snapshot_url && !missingImages.has(ev.snapshot_url) ? `<a href="${esc(ev.snapshot_url)}" target="_blank" title="Abrir a imagem"><img src="${esc(ev.snapshot_url)}" alt="Imagem do lance"></a>` : `<div class="rev-noimg">${ev.snapshot_url ? 'imagem indisponível' : 'sem imagem'}</div>`}
              ${ev.replay_id ? `<button class="small" data-replay="${esc(ev.replay_id)}" title="Ver o lance em câmera lenta">▶ Replay</button>` : ''}
            </div>
            <div class="rev-body">
              <div><b>${esc(r.reason)}</b>${call ? ` <span class="muted">· bola ${call}${dist}</span>` : ''}</div>
              <div class="rev-conf"><span class="conf-bar"><span style="width:${conf ?? 0}%"></span></span>
                <span class="muted small">confiança ${conf != null ? conf + '%' : '?'}</span> ${facts}</div>
              <div>${sug ? `Sugestão: <b>ponto ${esc(name(sug))}</b>` : '<span style="color:var(--warn)">Sem sugestão: decida pelo replay ou pela imagem</span>'}</div>
              <div class="row" style="gap:4px">
                ${sug && !finished ? `<button class="small primary" data-review="${r.id}" data-team="${sug}">${i === 0 ? '↵ ' : ''}Confirmar</button>` : ''}
                ${finished ? '' : `<button class="small" data-review="${r.id}" data-team="A">Ponto ${esc(m.team_a)}</button>
                <button class="small" data-review="${r.id}" data-team="B">Ponto ${esc(m.team_b)}</button>`}
                <button class="small ghost" data-review="${r.id}" data-team="">Descartar</button>
              </div>
            </div></div>`;
        }).join('') + (nrev > 6 ? `<p class="muted small">+ ${nrev - 6} lances na fila (resolva os de cima primeiro)</p>` : '')
      : '<div class="empty"><b>Nenhum lance para revisar</b>Decisões com confiança baixa (ou todas, no modo assistido) aparecem aqui antes de mudar o placar.</div>';
  };

  const post = (path, body) => attempt(async () => {
    store.match = await api(path, { method: 'POST', body });
    store.emit('match');
  });

  board.addEventListener('click', (e) => {
    const b = e.target.closest('button');
    if (!b) return;
    if (b.dataset.team && b.classList.contains('plus')) return post('/api/match/point', { team: b.dataset.team });
    if (b.dataset.swap) return post(`/api/match/points/${b.dataset.swap}/correct`, { team: b.dataset.team });
    if (b.dataset.void) return post(`/api/match/points/${b.dataset.void}/correct`, { team: null });
    if (b.dataset.restore) return post(`/api/match/points/${b.dataset.restore}/correct`, { team: b.dataset.team, note: 'Restaurado' });
    switch (b.id) {
      case 'undo': return post('/api/match/undo');
      case 'swap': return post('/api/match/swap-sides');
      case 'pause': return post('/api/match/pause');
      case 'resume': return post('/api/match/resume');
      case 'end': if (confirm('Encerrar a partida?')) post('/api/match/end'); return;
      case 'reset': if (confirm('Reiniciar a partida? Todos os pontos serão apagados.')) post('/api/match/reset'); return;
      case 'video': if (!store.match.video || confirm('Continuar só com o placar? Se estiver gravando, a gravação termina e fica salva.')) post('/api/match/video', { on: !store.match.video }); return;
      case 'close': attempt(() => api('/api/match/close', { method: 'POST' })).then(() => { location.hash = '#/'; }); return;
    }
  });
  el.addEventListener('click', (e) => {
    const r = e.target.closest('button[data-replay]');
    if (r) openReplay(r.dataset.replay);
  });
  el.querySelector('#rev-hint').addEventListener('click', (e) => {
    if (e.target.closest('#rev-discard') && confirm(`Descartar todos os ${store.match.pending_reviews.length} lances em revisão? O placar não muda.`)) {
      post('/api/match/reviews/discard-all');
    }
  });
  el.querySelector('#reviews').addEventListener('click', (e) => {
    const b = e.target.closest('button[data-review]');
    if (b) post(`/api/match/reviews/${b.dataset.review}/resolve`, { team: b.dataset.team || null });
  });

  const onKey = (e) => {
    if (!store.match || e.target.matches('input, select, textarea') || document.querySelector('dialog[open]')) return;
    if (e.key === 'ArrowLeft') { e.preventDefault(); post('/api/match/point', { side: 'left' }); }
    else if (e.key === 'ArrowRight') { e.preventDefault(); post('/api/match/point', { side: 'right' }); }
    else if (e.key === 'z' || e.key === 'Z') post('/api/match/undo');
    else if (e.key === 'Enter' && !e.target.matches('button, a')) {
      const r = store.match.pending_reviews[0];
      if (r && r.suggested_team) { e.preventDefault(); post(`/api/match/reviews/${r.id}/resolve`, { team: r.suggested_team }); }
    }
  };
  window.addEventListener('keydown', onKey);

  const paintCam = () => {
    const [lvl, label] = cameraLevel(store.camera);
    const p = el.querySelector('#v-cam');
    if (p) { p.className = 'pill ' + lvl; p.querySelector('span').textContent = label + (store.camera?.fps ? ` · ${store.camera.fps} fps` : ''); }
  };
  const MODE_HELP = {
    off: 'As decisões aparecem abaixo, mas o placar é só manual.',
    assist: 'Cada fim de rali vira uma sugestão em "Revisões pendentes"; o operador confirma com um toque (ou Enter).',
    auto: 'Decisões com confiança alta vão direto ao placar; as duvidosas vão para revisão. Validado apenas em simulação.',
  };
  const SIDE_TXT = { left: 'esquerdo', right: 'direito' };
  let modeLoaded = false;
  const paintVision = () => {
    const v = store.vision, p = el.querySelector('#v-proc');
    if (!p || !v) return;
    const ref = v.referee || {};
    const live = ref.state === 'live';
    const lvl = !v.enabled ? '' : live ? 'ok' : v.track ? 'ok' : 'warn';
    const ball = !v.enabled ? 'Análise desligada' : v.track ? (v.track.status === 'coasting' ? 'Bola escondida' : 'Rastreando') : 'Procurando a bola';
    const rally = !v.enabled ? '' : live ? ' · rali em jogo' : ' · aguardando saque';
    p.className = 'pill ' + lvl; p.querySelector('span').textContent = ball + rally;

    const sel = el.querySelector('#ref-mode');
    if (!modeLoaded && ref.mode) { sel.value = ref.mode; modeLoaded = true; }
    el.querySelector('#ref-help').textContent = (MODE_HELP[sel.value] || '')
      + (ref.camera_3d === false ? ' Sem câmera 3D (calibre a quadra): o saque não é reconhecido e o lado do último toque fica indefinido.' : '');
    const st = el.querySelector('#ref-state');
    st.className = 'pill ' + (!v.enabled ? '' : live ? 'ok' : 'warn');
    let stTxt = !v.enabled ? 'Análise desligada' : live ? 'Rali em jogo' : 'Aguardando saque';
    if (live && ref.rally) {
      const r = ref.rally;
      stTxt += r.serve_side ? ` · saque do lado ${SIDE_TXT[r.serve_side]}` : ' · iniciado pelo operador';
      if (r.serve_mismatch) stTxt += ' · ⚠ lado do saque ≠ placar';
    }
    st.querySelector('span').textContent = stTxt;
    const last = ref.last;
    const OUT = { awarded: 'ponto marcado', review: 'enviado para revisão', duplicate: 'já registrado', not_applied: 'não aplicado', error: 'erro' };
    el.querySelector('#ref-last').innerHTML = last ? `Última decisão: <b>${esc(last.decision.reason)}</b> → ${last.team ? 'ponto ' + esc(last.team === 'A' ? store.match?.team_a || 'A' : store.match?.team_b || 'B') : 'lado ' + esc(SIDE_TXT[last.decision.winner_side] || 'indefinido')}
      · conf. ${Math.round(last.decision.confidence * 100)}% · <span class="muted">${esc(OUT[last.outcome] || last.outcome)}${last.note ? ': ' + esc(last.note) : ''}</span>${last.replay_id ? ` <button class="small ghost" data-replay="${esc(last.replay_id)}">▶ Replay</button>` : ''}` : '<span class="muted">Nenhuma decisão ainda.</span>';
    el.querySelector('#ref-log').innerHTML = (ref.log || []).slice(-5).reverse().map(l => `<li>${esc(l.text)}</li>`).join('');
  };
  el.querySelector('#ref-mode').onchange = async (e) => {
    const r = await attempt(() => api('/api/referee/config', { method: 'PUT', body: { mode: e.target.value } }),
      { off: 'Arbitragem automática desligada', assist: 'Modo assistido', auto: 'Modo automático' }[e.target.value]);
    if (r && store.vision) { store.vision.referee = r; paintVision(); }
  };
  el.querySelector('#rally-start').onclick = () => attempt(() => api('/api/referee/rally', { method: 'POST' }), 'Rali iniciado');
  el.querySelector('#rally-end').onclick = () => attempt(() => api('/api/referee/rally/end', { method: 'POST' }), 'Rali encerrado');
  el.querySelector('#replay-now').onclick = async () => {
    const r = await attempt(() => api('/api/replays', { method: 'POST', body: { label: 'Pedido do operador' } }));
    if (r) openReplay(r.id, 'Replay (pedido do operador)');
  };
  paint(); paintCam(); paintVision();
  const off = store.on((kind) => { if (kind === 'match') paint(); if (kind === 'camera') paintCam(); if (kind === 'vision') paintVision(); });

  return () => {
    off();
    window.removeEventListener('keydown', onKey);
    const img = el.querySelector('#live');
    if (img) img.src = ''; // encerra a conexão MJPEG
  };
}
