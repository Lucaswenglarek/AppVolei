// Espectador: vídeo ao vivo, placar grande e replays. Não altera nada na partida.
import { api, esc, liveVideo, store } from '../api.js';
import { openReplay } from '../replay.js';

export async function render(el) {
  if (store.match === undefined) store.match = await api('/api/match');
  el.innerHTML = `<div class="watch">
      <div class="video-wrap" data-video><img id="live" alt="Vídeo ao vivo"></div>
      <section class="card watch-side"><div id="w-score"></div><div id="w-last" class="small"></div><ul class="points" id="w-points"></ul></section>
    </div>`;
  const $ = (id) => el.querySelector(id);
  const live = liveVideo($('#live'));
  let lastHtml = '';
  const paint = () => {
    live();
    const m = store.match;
    if (!m) { $('#w-score').innerHTML = '<div class="empty"><b>Nenhuma partida em andamento</b></div>'; $('#w-points').innerHTML = ''; return; }
    const [l, r] = m.sides.A === 'left' ? ['A', 'B'] : ['B', 'A'];
    const name = t => (t === 'A' ? m.team_a : m.team_b);
    const team = t => `<div class="w-team ${t}"><span class="w-name">${m.server === t ? '<span class="ball" title="Saque"></span>' : ''}${esc(name(t))}</span>
      <b>${m.score[t]}</b><span class="muted small">Sets: ${m.sets_won[t]}</span></div>`;
    $('#w-score').innerHTML = `<div class="w-score">${team(l)}<span class="muted">Set ${m.current_set}</span>${team(r)}</div>
      ${m.winner ? `<div class="banner win">Vitória de ${esc(name(m.winner))}</div>` : m.status === 'finished' ? '<div class="banner win">Partida encerrada</div>'
        : m.status === 'paused' ? '<div class="banner paused">Partida pausada</div>' : ''}`;
    $('#w-points').innerHTML = m.points.filter(p => p.applied).slice(-8).reverse().map(p => `<li>
      <span class="tag ${p.team}">${esc(name(p.team))}</span><span class="score-mini">${p.score_after ? p.score_after.join('–') : ''}</span><span class="spacer"></span>
      ${p.evidence?.replay_id ? `<button class="small" data-replay="${esc(p.evidence.replay_id)}">▶ Replay</button>` : ''}</li>`).join('')
      || '<li class="empty">Nenhum ponto ainda.</li>';
  };
  const paintLast = () => {
    const last = store.vision?.referee?.last;
    const html = last ? `Última decisão: <b>${esc(last.decision.reason)}</b>${last.replay_id ? ` <button class="small ghost" data-replay="${esc(last.replay_id)}">▶ Replay</button>` : ''}` : '';
    if (html !== lastHtml) { lastHtml = html; $('#w-last').innerHTML = html; }
  };
  el.querySelector('.watch').addEventListener('click', e => {
    const b = e.target.closest('[data-replay]');
    if (b) openReplay(b.dataset.replay);
  });
  paint(); paintLast();
  const off = store.on(k => { if (k === 'match') paint(); if (k === 'vision') paintLast(); });
  return () => { off(); const img = $('#live'); if (img) img.src = ''; };
}
