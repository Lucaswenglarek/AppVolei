// Roteador simples por hash: #/, #/match, #/camera, #/phone, #/court, #/analysis, #/validation, #/history, #/settings
import { api, esc, store, startLive, cameraLevel, missingImages } from './api.js';
import * as home from './views/home.js';
import * as match from './views/match.js';
import * as camera from './views/camera.js';
import * as phone from './views/phone.js';
import * as court from './views/court.js';
import * as analysis from './views/analysis.js';
import * as history from './views/history.js';
import * as validation from './views/validation.js';
import * as role from './views/role.js';
import * as watch from './views/watch.js';
import { renderEntry } from './views/entry.js';
import * as member from './views/member.js';
import * as account from './views/account.js';
import * as settings from './views/settings.js';

const entrar = { render: el => renderEntry(el, '', 'join') };
const conta = { render: el => renderEntry(el, '', 'login') };
const routes = { '': home, role, entrar: role, watch, match, camera, phone, court, analysis, validation, history, settings };
const TITLES = {
  '': 'Início', role: 'Entrar na partida', entrar: 'Entrar na partida', watch: 'Assistir', match: 'Partida', camera: 'Câmera', phone: 'Filmar', court: 'Quadra', analysis: 'Análise da bola',
  validation: 'Validação', history: 'Minhas partidas', account: 'Conta', settings: 'Configurações',
};
const view = document.getElementById('view');
let cleanup = null;
let currentRoute = '';
let routeSeq = 0;

const currentPath = () => location.hash.replace(/^#\/?/, '').split('?')[0];
async function route() {
  const name = currentPath();
  const isGuest = store.scope === 'match';
  const isUser = store.scope === 'user';
  const inMatch = { match, phone, watch, role };
  const mod = isGuest ? ({ match, phone, watch, entrar, conta }[name] || role)
    : isUser ? ((store.match ? inMatch[name] : null) || { history, account, entrar }[name] || member)
      : (name === 'account' && store.user ? account : routes[name] || home);
  if (typeof cleanup === 'function') { try { cleanup(); } catch (e) { console.error(e); } }
  cleanup = null;
  const seq = ++routeSeq;
  // cada tela em sua caixa: se outra for aberta antes de esta carregar, ela não aparece por cima
  const box = document.createElement('div');
  box.style.display = 'contents';
  view.replaceChildren(box);
  currentRoute = isUser ? (mod === member ? '' : name) : routes[name] || mod === account ? name : '';
  const tab = isGuest && !['match', 'phone', 'watch'].includes(name) ? 'role' : ['role', 'entrar'].includes(currentRoute) ? '' : currentRoute;
  document.querySelectorAll('#nav a, #tabs a').forEach(a => {
    const on = a.dataset.route === tab;
    a.classList.toggle('active', on);
    if (on) a.setAttribute('aria-current', 'page'); else a.removeAttribute('aria-current');
  });
  updateTitle();
  window.scrollTo(0, 0);
  const done = await mod.render(box);
  if (seq !== routeSeq) { if (typeof done === 'function') done(); return; }
  cleanup = done;
  refreshCourtDot();
}

// título da aba: tela atual + lances esperando revisão
const pendingCount = () => {
  const m = store.match;
  return m && m.status !== 'finished' ? (m.pending_reviews?.length || 0) : 0;
};
function updateTitle() {
  const n = pendingCount();
  document.title = `${n ? `(${n}) ` : ''}${TITLES[currentRoute] || 'Início'} · Beach Referee AI`;
}

// marcas no menu: revisões pendentes, câmera com problema, quadra não configurada
function updateNav() {
  const n = pendingCount();
  const badge = document.getElementById('badge-match');
  badge.hidden = !n;
  badge.textContent = n > 99 ? '99+' : String(n);
  const tabBadge = document.getElementById('tab-badge');
  tabBadge.hidden = !n;
  tabBadge.textContent = badge.textContent;
  badge.title = `${n} lance(s) aguardando revisão`;
  const [lvl, label] = cameraLevel(store.camera);
  const dot = document.getElementById('dot-camera');
  dot.hidden = lvl === 'ok' || !store.camera;
  dot.className = 'nav-dot ' + (lvl === 'bad' ? 'bad' : '');
  dot.title = label;
  updateTitle();
}

async function refreshCourtDot() {
  if (store.scope !== 'full') return;
  const c = await api('/api/court').catch(() => null);
  const dot = document.getElementById('dot-court');
  if (!c) return;
  dot.hidden = !!c.active;
  dot.title = 'Quadra não configurada: dentro/fora e arbitragem precisam dela';
}

// ------------------------------------------------------------ atalhos
const SHORTCUTS = [
  ['Em qualquer tela', [['?', 'mostra esta lista'], ['Esc', 'fecha janelas']]],
  ['Partida', [['←', 'ponto do lado esquerdo'], ['→', 'ponto do lado direito'], ['Z', 'desfaz o último ponto'],
    ['Enter', 'confirma a sugestão do primeiro lance em revisão']]],
  ['Replay do lance', [['← →', 'quadro a quadro'], ['Espaço', 'toca / pausa'], ['C', 'vai ao instante do contato']]],
  ['Validação (anotar vídeo)', [['← →', 'um quadro'], ['Shift + ← →', '10 quadros'], ['Espaço', 'toca / pausa'],
    ['S T Q F', 'saque, toque, quique, fim de rali'], ['[ ]', 'ponto da esquerda / direita'], ['Del', 'apaga o evento selecionado']]],
];
function showShortcuts() {
  if (document.querySelector('dialog.keys-dlg')) return;
  const dlg = document.createElement('dialog');
  dlg.className = 'keys-dlg';
  dlg.innerHTML = `<div class="row"><h2 style="margin:0">Atalhos de teclado</h2><span class="spacer"></span>
      <button class="small ghost" data-x>✕</button></div>
    ${SHORTCUTS.map(([g, list]) => `<div class="keys-group">${esc(g)}</div><dl class="keys">
      ${list.map(([k, d]) => `<dt>${k.split(' ').map(x => `<span class="kbd">${esc(x)}</span>`).join(' ')}</dt><dd>${esc(d)}</dd>`).join('')}</dl>`).join('')}`;
  document.body.appendChild(dlg);
  dlg.addEventListener('click', e => { if (e.target === dlg || e.target.closest('[data-x]')) dlg.close(); });
  dlg.addEventListener('close', () => dlg.remove());
  dlg.showModal();
}
document.getElementById('shortcuts').addEventListener('click', showShortcuts);

// imagem de lance que não existe mais (o registro de contatos guarda só os mais recentes)
document.addEventListener('error', (e) => {
  const img = e.target;
  if (!(img instanceof HTMLImageElement) || !img.closest('.rev-media')) return;
  missingImages.add(img.getAttribute('src'));
  const box = document.createElement('div');
  box.className = 'rev-noimg';
  box.textContent = 'imagem indisponível';
  (img.closest('a') || img).replaceWith(box);
}, true);
window.addEventListener('keydown', e => {
  if (e.key !== '?' || e.ctrlKey || e.metaKey || e.altKey) return;
  if (e.target instanceof Element && e.target.closest('input, select, textarea')) return;
  e.preventDefault();
  showShortcuts();
});

// celular: o que não cabe na barra de baixo
document.getElementById('more').addEventListener('click', () => {
  const dlg = document.createElement('dialog');
  dlg.className = 'more-dlg';
  dlg.innerHTML = `<div class="row"><h2 style="margin:0">Menu</h2><span class="spacer"></span><button class="small ghost" data-x aria-label="Fechar">✕</button></div>
    ${[...document.querySelectorAll('#nav a')].filter(a => !document.querySelector(`#tabs a[data-route="${a.dataset.route}"]:not([data-guest], [data-user])`) && !('user' in a.dataset && !store.user))
      .map(a => `<a href="${a.getAttribute('href')}"><i>${a.querySelector('i').textContent}</i> ${esc(a.querySelector('span').textContent)}</a>`).join('')}`;
  document.body.appendChild(dlg);
  dlg.addEventListener('click', e => { if (e.target === dlg || e.target.closest('[data-x], a')) dlg.close(); });
  dlg.addEventListener('close', () => dlg.remove());
  dlg.showModal();
});

function updateIndicators() {
  const cam = document.getElementById('cam-indicator');
  const [lvl, label] = cameraLevel(store.camera);
  cam.className = 'pill ' + lvl;
  cam.querySelector('span').textContent = label;
  if (store.camera) cam.title = [store.camera.message, ...(store.camera.issues || [])].join('\n');
  const ws = document.getElementById('ws-indicator');
  ws.className = 'pill ' + (store.connected ? 'ok' : 'bad');
  ws.querySelector('span').textContent = store.connected ? 'Servidor' : 'Sem servidor';
}

// ------------------------------------------------------- senha (Fase 6)
function showLogin(message = '') {
  if (typeof cleanup === 'function') { try { cleanup(); } catch (e) { console.error(e); } }
  cleanup = null;
  routeSeq++;
  document.body.classList.add('logged-out');
  document.getElementById('logout').hidden = true;
  renderEntry(view, message);
}

let needLogin = false;
window.addEventListener('auth-required', () => { if (!needLogin) { needLogin = true; showLogin('Sua sessão terminou. Entre de novo.'); } });
document.getElementById('logout').addEventListener('click', async () => {
  await api('/api/auth/logout', { method: 'POST' }).catch(() => {});
  location.reload();
});

function applyAccess(auth) {
  store.owner = !!auth.owner;
  const cl = document.body.classList;
  cl.toggle('guest', store.scope !== 'full');
  cl.toggle('visitor', store.scope === 'match');
  cl.toggle('user', !!store.user);
  cl.toggle('owner', store.owner);
}

async function boot() {
  const auth = await api('/api/auth/status').catch(() => ({ enabled: false, logged_in: true }));
  document.getElementById('logout').hidden = !(auth.enabled && auth.logged_in);
  if (auth.enabled && !auth.logged_in) { needLogin = true; showLogin(); return; }
  store.scope = auth.scope || 'full';
  store.user = auth.user || null;
  if (!auth.in_match) store.match = null;
  applyAccess(auth);
  let lastMatch = store.match?.id;
  store.on(async (kind) => {
    if (kind !== 'match' || store.scope === 'full' || store.match?.id === lastMatch) return;
    lastMatch = store.match?.id;
    applyAccess(await api('/api/auth/status').catch(() => ({})));
    // a partida acabou de entrar ou sair do ar para esta conta: a tela atual pode não valer mais
    if (store.scope === 'user' && ['match', 'phone', 'watch', 'role'].includes(currentPath())) route();
  });
  const markVideo = () => document.body.classList.toggle('manual', store.match?.video === false);
  store.on(k => { if (k === 'match') markVideo(); });
  store.on(updateIndicators);
  store.on(updateNav);
  window.addEventListener('hashchange', () => { if (!needLogin) route(); });
  startLive();
  updateIndicators();
  route();
}
boot();
