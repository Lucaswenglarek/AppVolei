// Entrada de quem usa a senha da partida: filmar ou acompanhar.
import { api, esc, store } from '../api.js';

export async function render(el) {
  if (store.match === undefined) store.match = await api('/api/match').catch(() => null);
  const paint = () => {
    const m = store.match;
    el.innerHTML = `
      <div class="page-head"><div><h1>${m ? `${esc(m.team_a)} × ${esc(m.team_b)}` : 'Partida'}</h1>
        <p>${m ? `Set ${m.current_set} · ${m.score.A} – ${m.score.B}. ` : ''}O que este celular vai fazer?</p></div></div>
      <div class="grid two">
        <a class="card role-card" href="#/phone"><h2>Filmar</h2><p>Este celular vira a câmera da quadra e a partida é gravada no computador.</p></a>
        <a class="card role-card" href="#/match"><h2>Acompanhar</h2><p>Placar, vídeo ao vivo, replays e lances para revisar.</p></a>
      </div>`;
  };
  paint();
  return store.on(k => { if (k === 'match') paint(); });
}
