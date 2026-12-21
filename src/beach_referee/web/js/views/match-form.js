// Formulário de nova partida, usado pelo administrador (Início) e pelas contas.
import { api, attempt, esc, store } from '../api.js';

export const matchForm = (presets, canInvite) => `
    <form id="new-match" class="stack">
      <div><label for="vd">Como marcar</label><select id="vd" name="video">
        <option value="true">Com vídeo (um celular filma)</option><option value="false">Só placar, à mão (sem vídeo)</option></select></div>
      <div class="fields">
        <div><label for="ta">Equipe A</label><input id="ta" name="team_a" value="Equipe A" maxlength="40" required></div>
        <div><label for="tb">Equipe B</label><input id="tb" name="team_b" value="Equipe B" maxlength="40" required></div>
      </div>
      <div><label for="pr">Formato</label><select id="pr" name="preset">${Object.entries(presets)
        .map(([k, v]) => `<option value="${k}">${esc(v.label)}</option>`).join('')}</select></div>
      <div class="fields">
        <div><label for="fs">Saque inicial</label>
          <select id="fs" name="first_server"><option value="A">Equipe A</option><option value="B">Equipe B</option></select></div>
        <div><label for="sd">Equipe A começa do lado</label>
          <select id="sd" name="team_a_side"><option value="left">Esquerdo (na imagem)</option><option value="right">Direito (na imagem)</option></select></div>
      </div>
      <div><label for="mp">Senha da partida (para outros celulares entrarem)</label>
        ${canInvite ? '<input id="mp" name="password" minlength="6" maxlength="200" autocomplete="off" autocapitalize="off" spellcheck="false" placeholder="Opcional, 6 caracteres ou mais">'
          : '<p class="small muted" style="margin:0">Para usar, crie antes a senha do painel em <a href="#/settings">Configurações</a>.</p>'}</div>
      <div class="row"><button class="primary" type="submit">Criar partida</button></div>
    </form>`;

export function bindMatchForm(form) {
  form.addEventListener('submit', async (e) => {
    e.preventDefault();
    const m = store.match;
    if (m && m.status !== 'finished' &&
        !confirm('A partida em andamento fica salva no Histórico. Iniciar uma nova?')) return;
    const body = Object.fromEntries(new FormData(form));
    body.video = body.video === 'true';
    const r = await attempt(() => api('/api/match', { method: 'POST', body }));
    if (r) { store.match = r; store.emit('match'); location.hash = r.video ? '#/role' : '#/match'; }
  });
}
