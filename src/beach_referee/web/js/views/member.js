// Início de quem entrou com uma conta.
import { api, esc, store } from '../api.js';
import { bindMatchForm, matchForm } from './match-form.js';

export async function render(el) {
  const presets = await api('/api/presets');
  el.innerHTML = `<div class="entry wide">
      <h1>Olá, ${esc(store.user?.name || '')}</h1>
      <div id="live"></div>
      <a class="btn choice" href="#/entrar"><b>Entrar em uma partida</b><span>Tenho o ID e a senha da partida</span></a>
      <a class="btn choice" href="#/history"><b>Minhas partidas</b><span>Placares e relatórios das que você criou</span></a>
    </div>`;
  const live = el.querySelector('#live');
  let key = '';
  const paint = () => {
    const m = store.match;
    const on = !!(m && m.status !== 'finished');
    const k = on ? `${m.id}|${m.score.A}|${m.score.B}|${m.current_set}` : 'none';
    if (k === key) return;
    key = k;
    live.innerHTML = on ? `<section class="card stack"><h2 style="margin:0">Partida em andamento</h2>
        <p style="margin:0">${esc(m.team_a)} <b>${m.score.A} × ${m.score.B}</b> ${esc(m.team_b)} · Set ${m.current_set}</p>
        <a class="btn primary" href="#/role">Filmar, assistir ou convidar</a></section>`
      : `<section class="card"><h2>Criar partida</h2>${matchForm(presets, true)}</section>`;
    if (!on) bindMatchForm(live.querySelector('#new-match'));
  };
  paint();
  return store.on(paint);
}
