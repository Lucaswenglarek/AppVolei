// Primeira tela de quem ainda não entrou: partida (ID + senha), conta ou administrador.
import { api, esc } from '../api.js';

const codeFromLink = () => (new URLSearchParams(location.hash.split('?')[1] || '').get('p') || '').slice(0, 5).toUpperCase();
const pwField = (label, auto, extra = '') => `<div><label for="pw">${label}</label>
  <input id="pw" type="password" autocomplete="${auto}" autocapitalize="off" spellcheck="false" maxlength="200" required ${extra}></div>
  <label class="inl"><input type="checkbox" id="show"> Mostrar a senha</label>`;
const userField = `<div><label for="user">Usuário</label><input id="user" autocomplete="username" autocapitalize="none"
  spellcheck="false" minlength="3" maxlength="20" required></div>`;

const FORMS = {
  join: {
    title: 'Entrar na partida', button: 'Entrar', next: '#/role', url: '/api/auth/login',
    html: () => `<div><label for="code">ID da partida</label><input id="code" class="code-in" maxlength="5" minlength="5" autocomplete="off"
        autocapitalize="characters" spellcheck="false" required value="${esc(codeFromLink())}" placeholder="Ex.: K7M2P"></div>
      ${pwField('Senha da partida', 'off')}`,
    body: v => ({ code: v('#code'), password: v('#pw') }),
  },
  login: {
    title: 'Entrar na conta', button: 'Entrar', next: '#/', url: '/api/auth/login',
    html: () => userField + pwField('Senha', 'current-password'),
    body: v => ({ username: v('#user'), password: v('#pw') }),
  },
  register: {
    title: 'Criar conta', button: 'Criar conta', next: '#/', url: '/api/users/register',
    html: () => `<div><label for="name">Seu nome</label><input id="name" autocomplete="name" maxlength="40" required></div>
      ${userField}${pwField('Senha (8 caracteres ou mais)', 'new-password', 'minlength="8"')}
      <p class="small muted" style="margin:0">Guarde a senha: se esquecer, só quem administra o painel pode trocar. Não repita uma senha que você usa em outro lugar.</p>`,
    body: v => ({ name: v('#name'), username: v('#user'), password: v('#pw') }),
  },
  admin: {
    title: 'Administrador', button: 'Entrar', next: '#/', url: '/api/auth/login',
    html: () => pwField('Senha do painel', 'current-password'),
    body: v => ({ password: v('#pw') }),
  },
};

// `only`: mostra direto um formulário para quem já está dentro; "Voltar" leva ao início.
export async function renderEntry(el, message = '', only = '') {
  const auth = await api('/api/auth/status').catch(() => ({}));
  const choice = (kind, title, desc, cls = '') => `<button class="choice ${cls}" data-go="${kind}"><b>${title}</b><span>${desc}</span></button>`;
  const choose = () => {
    if (only) { location.hash = '#/'; return; }
    el.innerHTML = `<div class="entry">
      <h1>Vôlei de praia</h1>
      ${message ? `<p class="entry-msg">${esc(message)}</p>` : ''}
      ${choice('join', 'Entrar em uma partida', 'Tenho o ID e a senha da partida', 'primary')}
      ${choice('login', 'Entrar na minha conta', 'Para criar partidas e ver as anteriores')}
      ${auth.registration_open ? choice('register', 'Criar conta', 'Nome, usuário e senha') : ''}
      <button class="ghost small" data-go="admin">Sou o administrador</button></div>`;
    el.querySelectorAll('[data-go]').forEach(b => b.addEventListener('click', () => form(b.dataset.go)));
  };

  const form = (kind) => {
    const f = FORMS[kind];
    el.innerHTML = `<div class="entry">
      <button class="ghost small" id="back">← Voltar</button>
      <h1>${f.title}</h1>
      <form id="login" class="stack">${f.html()}
        <p id="login-err" class="small" role="alert"></p>
        <button class="primary choice" type="submit"><b>${f.button}</b></button>
      </form></div>`;
    const pw = el.querySelector('#pw');
    el.querySelector('#back').addEventListener('click', choose);
    el.querySelector('#show').addEventListener('change', e => { pw.type = e.target.checked ? 'text' : 'password'; });
    [...el.querySelectorAll('#login input:not([type=checkbox])')].find(i => !i.value)?.focus();
    el.querySelector('#login').addEventListener('submit', async (e) => {
      e.preventDefault();
      const btn = e.target.querySelector('[type=submit]');
      btn.disabled = true;
      try {
        await api(f.url, { method: 'POST', body: f.body(q => el.querySelector(q).value) });
        history.replaceState(null, '', f.next);
        location.reload();
      } catch (err) {
        el.querySelector('#login-err').textContent = err.message;
        btn.disabled = false;
      }
    });
  };

  if (only) form(only); else if (codeFromLink()) form('join'); else choose();
}
