// Partidas de quem está usando: placar, pontos e vídeos. Cada pessoa vê só as que criou.
import { api, attempt, esc, toast } from '../api.js';

const STATUS = { finished: 'Encerrada', in_progress: 'Em andamento', paused: 'Pausada' };
const when = (d, opts = { dateStyle: 'short', timeStyle: 'short' }) => new Date(d).toLocaleString('pt-BR', opts);

export async function render(el) {
  el.innerHTML = `<div class="page-head"><div><h1>Minhas partidas</h1>
      <p>Só você vê estas partidas e os vídeos delas.</p></div></div>
    <div id="list" class="hist"></div>
    <dialog id="detail" class="hist-dlg"></dialog>`;
  const list = el.querySelector('#list');
  const dlg = el.querySelector('#detail');

  const load = async () => {
    const items = await api('/api/matches');
    list.innerHTML = items.map(m => `<section class="card">
        <div class="hist-head"><b>${esc(m.team_a)} × ${esc(m.team_b)}</b>
          <span class="muted">${(m.sets || []).map(s => s.join('–')).join(' · ')}</span></div>
        <p class="small muted">${when(m.created_at)} · ${STATUS[m.status] || ''}${m.winner ? ` · venceu ${esc(m.winner === 'A' ? m.team_a : m.team_b)}` : ''}</p>
        <div class="row">
          <button class="${m.videos ? 'primary' : ''}" data-view="${m.id}">${m.videos ? `▶ Ver vídeo${m.videos > 1 ? ` (${m.videos} partes)` : ''}` : 'Ver pontos'}</button>
          <button data-full data-open="${m.id}" title="Volta a partida para a tela Partida">Abrir</button>
          <a class="btn" href="/api/matches/${encodeURIComponent(m.id)}/report.csv">CSV</a>
          <span class="spacer"></span><button class="ghost danger" data-del="${m.id}" data-videos="${m.videos}">Excluir</button>
        </div></section>`).join('')
      || '<div class="empty"><b>Nenhuma partida ainda</b>Crie uma na tela <a href="#/">Início</a>.</div>';
  };

  const show = async (id) => {
    const base = `/api/matches/${encodeURIComponent(id)}`;
    const got = await attempt(() => Promise.all([api(base), api(`${base}/videos`)]));
    if (!got) return;
    const [m, videos] = got;
    const name = t => (t === 'A' ? m.team_a : m.team_b);
    dlg.innerHTML = `<div class="row"><h2 style="margin:0">${esc(m.team_a)} × ${esc(m.team_b)}</h2><span class="spacer"></span>
        <button class="small ghost" data-x aria-label="Fechar">✕</button></div>
      <p class="muted">${m.sets.map(s => `${s.a}–${s.b}`).join(' · ')} ${m.winner ? '· vencedor: ' + esc(name(m.winner)) : ''}</p>
      <div id="player"></div>
      <h3>Pontos</h3>
      <ul class="points">${m.points.map((p, i) => `<li class="${p.applied ? '' : 'void'}">
        <span class="muted small">${i + 1}</span><span class="tag ${p.team}">${esc(name(p.team))}</span>
        <span class="score-mini">${p.score_after ? p.score_after.join('–') : '—'}</span>
        <span class="small muted">${p.set ? 'Set ' + p.set : ''} · ${when(p.created_at, { timeStyle: 'short' })} ${esc(p.note || '')}</span></li>`).join('')
        || '<li class="empty">Nenhum ponto marcado.</li>'}</ul>`;
    paintVideos(base, videos, 0);
    if (!dlg.open) dlg.showModal();
  };

  const paintVideos = (base, videos, i) => {
    const box = dlg.querySelector('#player');
    if (!videos.length) { box.innerHTML = '<p class="small muted">Sem vídeo gravado.</p>'; return; }
    const v = videos[Math.min(i, videos.length - 1)];
    const url = `${base}/videos/${encodeURIComponent(v.name)}`;
    box.innerHTML = `<video controls playsinline preload="metadata" src="${esc(url)}"></video>
      <p class="small" id="v-err" hidden style="color:var(--warn)">Este navegador não abre o formato deste vídeo. Baixe para assistir.</p>
      ${videos.length > 1 ? `<div class="row">${videos.map((x, k) => `<button class="small ${x === v ? 'primary' : ''}" data-part="${k}">Parte ${k + 1}</button>`).join('')}</div>` : ''}
      <div class="row"><a class="btn small" href="${esc(url)}?download=true">Baixar (${v.size_mb} MB)</a>
        <button class="small ghost danger" id="v-del">Excluir este vídeo</button></div>`;
    const video = box.querySelector('video');
    video.addEventListener('error', () => { box.querySelector('#v-err').hidden = false; });
    box.querySelectorAll('[data-part]').forEach(b => b.addEventListener('click', () => paintVideos(base, videos, Number(b.dataset.part))));
    box.querySelector('#v-del').addEventListener('click', async () => {
      if (!confirm('Excluir este vídeo? Não dá para desfazer. O placar continua salvo.')) return;
      release();
      const left = await attempt(() => api(url, { method: 'DELETE' }), 'Vídeo excluído');
      paintVideos(base, left || videos, 0);
      load();
    });
  };
  // solta o arquivo: o Windows não apaga vídeo aberto
  const release = () => { const v = dlg.querySelector('video'); if (v) { v.pause(); v.removeAttribute('src'); v.load(); } };

  dlg.addEventListener('click', (e) => { if (e.target === dlg || e.target.closest('[data-x]')) dlg.close(); });
  dlg.addEventListener('close', () => { release(); dlg.innerHTML = ''; });
  list.addEventListener('click', async (e) => {
    const b = e.target.closest('button');
    if (!b) return;
    if (b.dataset.view) show(b.dataset.view);
    else if (b.dataset.open) {
      const r = await attempt(() => api(`/api/matches/${encodeURIComponent(b.dataset.open)}/open`, { method: 'POST' }));
      if (r) location.hash = '#/match';
    } else if (b.dataset.del && confirm(`Excluir esta partida${Number(b.dataset.videos) ? ' e os vídeos dela' : ''}? Não dá para desfazer.`)) {
      await attempt(() => api(`/api/matches/${encodeURIComponent(b.dataset.del)}`, { method: 'DELETE' }), 'Partida excluída');
      load().catch(err => toast(err.message, true));
    }
  });
  await load();
  return release;
}
