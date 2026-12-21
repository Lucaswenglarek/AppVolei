// A própria conta: dados, troca de senha e saída.
import { api, attempt, esc, store, toast } from '../api.js';

export async function render(el) {
  const min = store.user.admin ? 12 : 8;
  el.innerHTML = `<div class="entry">
      <div><h1>${esc(store.user.name)}</h1><p class="muted" style="margin:0">Usuário: ${esc(store.user.username)}${store.user.admin ? ' · administrador' : ''}</p></div>
      <a class="btn" href="#/history">Minhas partidas</a>
      <section class="card"><h2>Trocar senha</h2>
        <form id="mypw" class="stack">
          <div><label for="cur">Senha atual</label><input id="cur" type="password" autocomplete="current-password" required></div>
          <div><label for="n1">Nova senha (${min} caracteres ou mais)</label><input id="n1" type="password" autocomplete="new-password" minlength="${min}" maxlength="200" required></div>
          <div><label for="n2">Repita a nova senha</label><input id="n2" type="password" autocomplete="new-password" required></div>
          <button class="primary" type="submit">Trocar senha</button>
          <p class="small muted" style="margin:0">Sua conta sai dos outros aparelhos.</p>
        </form></section>
      <button id="out">Sair da conta</button></div>`;
  el.querySelector('#mypw').addEventListener('submit', async (e) => {
    e.preventDefault();
    const [current, a, b] = ['#cur', '#n1', '#n2'].map(q => el.querySelector(q).value);
    if (a !== b) { toast('As senhas novas não conferem', true); return; }
    if (await attempt(() => api('/api/users/me/password', { method: 'PUT', body: { current, new: a } }), 'Senha trocada')) e.target.reset();
  });
  el.querySelector('#out').addEventListener('click', () => document.getElementById('logout').click());
}
