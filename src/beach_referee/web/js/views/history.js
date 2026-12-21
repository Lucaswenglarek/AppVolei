import { api, attempt, esc, store } from '../api.js';

const STATUS = { finished: 'Encerrada', in_progress: 'Em andamento', paused: 'Pausada' };

export async function render(el) {
  el.innerHTML = `<div class="page-head"><div><h1>Histórico</h1>
      <p>${store.scope === 'full' ? 'Partidas salvas neste computador. "Abrir" volta a partida para a tela Partida.' : 'Partidas que você criou.'}</p></div></div>
    <section class="card"><div id="list" class="scroll-x"></div></section>
    <dialog id="detail"></dialog>`;
  const list = el.querySelector('#list');
  const dlg = el.querySelector('#detail');

  const load = async () => {
    const items = await api('/api/matches');
    if (!items.length) {
      list.innerHTML = '<div class="empty"><b>Nenhuma partida ainda</b>Inicie uma na tela <a href="#/">Início</a>.</div>';
      return;
    }
    list.innerHTML = `<table><thead><tr><th>Data</th><th>Partida</th><th>Sets</th><th>Status</th><th></th></tr></thead><tbody>
      ${items.map(m => `<tr>
        <td style="white-space:nowrap">${new Date(m.created_at).toLocaleString('pt-BR', { dateStyle: 'short', timeStyle: 'short' })}</td>
        <td>${esc(m.team_a)} × ${esc(m.team_b)}${m.winner ? ` <span class="tag ${m.winner}">venceu ${esc(m.winner === 'A' ? m.team_a : m.team_b)}</span>` : ''}${m.created_by ? `<div class="small muted" data-full>criada por ${esc(m.created_by)}</div>` : ''}</td>
        <td>${(m.sets || []).map(s => s.join('–')).join(' · ')}</td>
        <td><span class="pill ${m.status === 'finished' ? '' : 'ok'}" style="padding:2px 8px;font-size:12px">${m.status === 'finished' ? '' : '<i class="dot"></i>'}${STATUS[m.status] || m.status || ''}</span></td>
        <td><div class="row" style="justify-content:flex-end;gap:4px;flex-wrap:nowrap">
          <button class="small" data-view="${m.id}" title="Ver os pontos">Ver</button>
          <button class="small" data-full data-open="${m.id}" title="Abrir na tela Partida">Abrir</button>
          <a class="btn small" href="/api/matches/${encodeURIComponent(m.id)}/report.csv" title="Baixar relatório CSV">CSV</a>
          <button class="small ghost icon danger" data-full data-del="${m.id}" title="Excluir do histórico">✕</button>
        </div></td></tr>`).join('')}
      </tbody></table>`;
  };

  list.addEventListener('click', async (e) => {
    const b = e.target.closest('button');
    if (!b) return;
    if (b.dataset.view) {
      const m = await attempt(() => api(`/api/matches/${encodeURIComponent(b.dataset.view)}`));
      if (!m) return;
      const name = t => (t === 'A' ? m.team_a : m.team_b);
      dlg.innerHTML = `<h2>${esc(m.team_a)} × ${esc(m.team_b)}</h2>
        <p class="muted">${m.sets.map(s => `${s.a}–${s.b}`).join(' · ')} ${m.winner ? '· vencedor: ' + esc(name(m.winner)) : ''}</p>
        <ul class="points">${m.points.map((p, i) => `<li class="${p.applied ? '' : 'void'}">
          <span class="muted small">${i + 1}</span><span class="tag ${p.team}">${esc(name(p.team))}</span>
          <span class="score-mini">${p.score_after ? p.score_after.join('–') : '—'}</span>
          <span class="small muted">${p.set ? 'Set ' + p.set : ''} · ${esc(p.source)} · ${new Date(p.created_at).toLocaleTimeString('pt-BR')} ${esc(p.note || '')}</span></li>`).join('')}</ul>
        <div class="row" style="margin-top:12px"><span class="muted small">${m.points.length} pontos</span><span class="spacer"></span><button id="close-dlg">Fechar</button></div>`;
      dlg.querySelector('#close-dlg').onclick = () => dlg.close();
      dlg.showModal();
    } else if (b.dataset.open) {
      const r = await attempt(() => api(`/api/matches/${encodeURIComponent(b.dataset.open)}/open`, { method: 'POST' }));
      if (r) location.hash = '#/match';
    } else if (b.dataset.del && confirm('Excluir esta partida do histórico? Esta ação não pode ser desfeita.')) {
      await attempt(() => api(`/api/matches/${encodeURIComponent(b.dataset.del)}`, { method: 'DELETE' }), 'Partida excluída');
      load();
    }
  });
  await load();
}
