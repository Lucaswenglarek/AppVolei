// Primeira tela de quem ainda não entrou: entrar em uma partida (ID + senha) ou criar (senha do painel).
import { api, esc } from '../api.js';

const codeFromLink = () => (new URLSearchParams(location.hash.split('?')[1] || '').get('p') || '').slice(0, 5).toUpperCase();

export function renderEntry(el, message = '') {
  const choose = () => {
    el.innerHTML = `<div class="entry">
      <h1>Vôlei de praia</h1>
      ${message ? `<p class="entry-msg">${esc(message)}</p>` : ''}
      <button class="choice primary" data-go="join"><b>Entrar em uma partida</b><span>Tenho o ID e a senha da partida</span></button>
      <button class="choice" data-go="create"><b>Criar partida</b><span>Tenho a senha do painel</span></button></div>`;
    el.querySelectorAll('[data-go]').forEach(b => b.addEventListener('click', () => form(b.dataset.go)));
  };

  const form = (kind) => {
    const join = kind === 'join';
    const code = join ? codeFromLink() : '';
    el.innerHTML = `<div class="entry">
      <button class="ghost small" id="back">← Voltar</button>
      <h1>${join ? 'Entrar na partida' : 'Criar partida'}</h1>
      <form id="login" class="stack">
        ${join ? `<div><label for="code">ID da partida</label><input id="code" class="code-in" maxlength="5" minlength="5" autocomplete="off"
            autocapitalize="characters" spellcheck="false" required value="${esc(code)}" placeholder="Ex.: K7M2P"></div>` : ''}
        <div><label for="pw">${join ? 'Senha da partida' : 'Senha do painel'}</label>
          <input id="pw" type="password" autocomplete="${join ? 'off' : 'current-password'}" autocapitalize="off" spellcheck="false" required></div>
        <label class="inl"><input type="checkbox" id="show"> Mostrar a senha</label>
        <p id="login-err" class="small" role="alert"></p>
        <button class="primary choice" type="submit"><b>${join ? 'Entrar' : 'Continuar'}</b></button>
      </form></div>`;
    const pw = el.querySelector('#pw');
    el.querySelector('#back').addEventListener('click', choose);
    el.querySelector('#show').addEventListener('change', e => { pw.type = e.target.checked ? 'text' : 'password'; });
    (join && !code ? el.querySelector('#code') : pw).focus();
    el.querySelector('#login').addEventListener('submit', async (e) => {
      e.preventDefault();
      const btn = e.target.querySelector('[type=submit]');
      btn.disabled = true;
      try {
        await api('/api/auth/login', { method: 'POST', body: { password: pw.value, code: join ? el.querySelector('#code').value : '' } });
        history.replaceState(null, '', join ? '#/role' : '#/');
        location.reload();
      } catch (err) {
        el.querySelector('#login-err').textContent = err.message;
        pw.select();
        btn.disabled = false;
      }
    });
  };

  if (codeFromLink()) form('join'); else choose();
}
