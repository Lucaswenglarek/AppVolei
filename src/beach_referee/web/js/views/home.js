import { api, esc, store, cameraLevel } from '../api.js';
import { bindMatchForm, matchForm } from './match-form.js';

const MODE = { off: 'desligada (só mostra)', assist: 'assistida (você confirma cada ponto)', auto: 'automática (dúvidas vão para revisão)' };

export async function render(el) {
  const [presets, court, current, auth] = await Promise.all([
    api('/api/presets'), api('/api/court'), api('/api/match'), api('/api/auth/status'),
  ]);
  if (store.match === undefined) store.match = current;
  el.innerHTML = `
    <div class="page-head"><div><h1>Início</h1>
      <p>Prepare a câmera e a quadra, depois inicie a partida.</p></div></div>
    <div class="grid two">
      <section class="card stack" id="match-card"></section>
      <section class="card stack">
        <h2>Para começar</h2>
        <ol class="setup" id="setup"></ol>
        <p class="small muted">A arbitragem só foi medida na simulação. Para medir na sua quadra, use
          <a href="#/validation">Validação</a>.</p>
      </section>
    </div>
    <section class="card" style="margin-top:16px">
      <div class="row"><h2 style="margin:0">Agora</h2></div>
      <dl class="kv" id="sys-status" style="margin-top:10px"></dl>
    </section>
    <div class="grid cards" style="margin-top:16px">
      ${card('#/history', '☰', 'Minhas partidas', 'Vídeos, placares e relatórios CSV')}
      ${card('#/analysis', '◎', 'Análise da bola', 'Rastreamento, contatos e clipes')}
      ${card('#/validation', '✓', 'Validação', 'Anotar vídeos e medir a precisão')}
      ${card('#/settings', '⚙', 'Configurações', 'Revisão, replay, senha e vídeo')}
    </div>`;

  const formHtml = matchForm(presets, auth.enabled);

  // ---------------------------------------------------------------- partida
  // o cabeçalho (placar) é redesenhado a cada ponto; o formulário só quando a partida muda,
  // para não apagar o que estiver sendo digitado
  const matchCard = el.querySelector('#match-card');
  matchCard.innerHTML = '<div id="mc-head" class="stack"></div><div id="mc-form"></div>';
  const head = matchCard.querySelector('#mc-head');
  const formBox = matchCard.querySelector('#mc-form');
  let headKey = '', formKey = '';
  const paintMatch = () => {
    const m = store.match;
    const live = !!(m && m.status !== 'finished');
    const n = live ? (m.pending_reviews?.length || 0) : 0;
    const hk = live ? `${m.id}|${m.score.A}|${m.score.B}|${m.current_set}|${m.status}|${n}` : 'none';
    if (hk !== headKey) {
      headKey = hk;
      const sets = m && m.sets ? m.sets.map(x => Array.isArray(x) ? x.join('–') : `${x.a}–${x.b}`).join(' · ') : '';
      head.innerHTML = !live ? `<h2 style="margin:0">Nova partida</h2>
        ${m ? `<p class="small muted" style="margin:0">Última: ${esc(m.team_a)} × ${esc(m.team_b)}${sets ? ` (${sets})` : ''}${m.winner ? ` · venceu ${esc(m.winner === 'A' ? m.team_a : m.team_b)}` : ''} · <a href="#/history">Histórico</a></p>` : ''}` : `
        <div class="row"><h2 style="margin:0">Partida ${m.status === 'paused' ? '(pausada)' : 'em andamento'}</h2>
          <span class="spacer"></span><span class="muted small">Set ${m.current_set}</span></div>
        <div class="hero-score">
          <span>${esc(m.team_a)}</span><span class="n A">${m.score.A}</span><span class="muted">×</span>
          <span class="n B">${m.score.B}</span><span>${esc(m.team_b)}</span></div>
        ${n ? `<p style="margin:0;color:var(--warn)">⚠ ${n} lance(s) aguardando sua revisão.</p>` : ''}
        <div class="row"><a class="btn primary" href="#/role">Filmar, assistir ou convidar</a><a class="btn" href="#/match">Abrir placar</a></div>`;
    }
    const fk = live ? `live-${m.id}` : 'none';
    if (fk !== formKey) {
      formKey = fk;
      formBox.innerHTML = live
        ? `<details style="margin-top:12px"><summary class="muted small" style="cursor:pointer">Criar outra partida</summary>
            <div style="margin-top:12px">${formHtml}</div></details>`
        : `<div style="margin-top:12px">${formHtml}</div>`;
      bindMatchForm(formBox.querySelector('#new-match'));
    }
  };
  // ----------------------------------------------------- passos e status
  const setup = el.querySelector('#setup');
  const status = el.querySelector('#sys-status');
  const step = (ok, title, desc, href, action) => `<li class="${ok ? 'ok' : 'todo'}">
      <span class="ck">${ok ? '✓' : '!'}</span>
      <div><div class="t">${title}</div><div class="d">${desc}</div></div>
      ${ok ? '' : `<a class="btn small" href="${href}">${action}</a>`}</li>`;
  const paint = () => {
    paintMatch();
    const cam = store.camera;
    const [lvl, camLabel] = cameraLevel(cam);
    const v = store.vision;
    const ref = v?.referee;
    const camOk = lvl === 'ok';
    const courtOk = !!court.active;
    const anaOk = !!v?.enabled;
    setup.innerHTML = [
      step(camOk, 'Câmera', camOk ? `${esc(camLabel)}${cam?.resolution ? ` · ${cam.resolution.join('×')} @ ${cam.fps} fps` : ''}` : esc(camLabel || 'Não conectada'), '#/camera', 'Conectar'),
      step(courtOk, 'Quadra calibrada', courtOk ? esc(court.active.name) : 'Sem ela não há dentro/fora nem arbitragem', '#/court', 'Calibrar'),
      step(anaOk, 'Análise da bola', anaOk ? (v.track ? 'Rastreando a bola' : 'Ligada, procurando a bola') : 'Desligada', '#/analysis', 'Ligar'),
      step(!!ref, 'Arbitragem', ref ? MODE[ref.mode] || ref.mode : 'Aguardando a análise', '#/match', 'Abrir'),
    ].join('');
    status.innerHTML = `
      <dt>Rali</dt><dd>${ref ? (ref.state === 'live' ? 'em jogo' : 'aguardando saque') : '—'}</dd>
      <dt>Contatos na areia</dt><dd>${v?.contacts ? `${v.contacts.total} detectados${v.contacts.needs_review ? ` · <a href="#/analysis">${v.contacts.needs_review} marcados para conferir</a>` : ''}` : '—'}</dd>
      <dt>Trajetórias</dt><dd>${v ? v.trajectories : '—'}</dd>`;
  };
  paint();
  return store.on(paint);
}

function card(href, icon, title, desc) {
  return `<a class="card link" href="${href}"><div class="big-icon">${icon}</div><h2>${title}</h2><div class="muted small">${desc}</div></a>`;
}
