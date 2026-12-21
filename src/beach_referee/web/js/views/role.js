// Depois de criar ou entrar na partida: o que este aparelho vai fazer.
import { api, esc, store, toast } from '../api.js';

export async function render(el) {
  const [auth, match] = await Promise.all([api('/api/auth/status'), api('/api/match')]);
  store.match = match;
  const visitor = store.scope === 'match';
  const full = store.scope === 'full' || store.owner;
  const access = full && match ? await api('/api/auth/match').catch(() => null) : null;
  if (!match) {
    el.innerHTML = `<div class="entry"><h1>Nenhuma partida</h1><p class="muted">Crie uma partida para filmar ou assistir.</p>
      ${visitor ? '' : '<a class="btn primary choice" href="#/"><b>Criar partida</b></a>'}</div>`;
    return undefined;
  }
  const code = auth.match_code;
  el.innerHTML = `<div class="entry wide">
      <div><h1 id="r-title"></h1><p class="muted" id="r-score" style="margin:0"></p></div>
      <a class="btn choice primary" href="#/phone" data-video><b>Filmar</b><span>Este celular é a câmera da quadra</span></a>
      <a class="btn choice" href="#/watch"><b>Assistir</b><span>${match.video ? 'Vídeo ao vivo, placar e replays' : 'Placar ao vivo'}</span></a>
      <a class="btn choice" href="#/match"><b>Marcar pontos</b><span>Placar e lances para revisar</span></a>
      <section class="card invite">
        <div><span class="muted small">ID da partida</span><div class="code">${esc(code)}</div></div>
        <span class="spacer"></span><button id="share">Convidar</button>
        <p class="small muted">${!full ? 'Para entrar, a pessoa também precisa da senha da partida.'
          : access?.enabled ? 'Envie o convite e passe a senha da partida.'
            : 'Esta partida está sem senha, então ninguém entra pelo ID. <a href="#/match">Criar senha</a>'}</p>
      </section>
      ${visitor ? '<a class="btn ghost small" href="#/conta">Entrar na minha conta</a>' : ''}</div>`;
  el.querySelector('#share').addEventListener('click', async () => {
    const url = `${location.origin}/#/entrar?p=${code}`;
    try {
      if (navigator.share) await navigator.share({ title: 'Partida de vôlei', text: `Entre na partida ${code}`, url });
      else { await navigator.clipboard.writeText(url); toast('Link copiado'); }
    } catch (e) { if (e.name !== 'AbortError') toast(`Copie o endereço: ${url}`); }
  });
  const paint = () => {
    const m = store.match;
    if (!m) return;
    el.querySelector('#r-title').textContent = `${m.team_a} × ${m.team_b}`;
    el.querySelector('#r-score').textContent = m.status === 'finished' ? 'Partida encerrada' : `Set ${m.current_set} · ${m.score.A} a ${m.score.B}`;
  };
  paint();
  return store.on(k => { if (k === 'match') paint(); });
}
