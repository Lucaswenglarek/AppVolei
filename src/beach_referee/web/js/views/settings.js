import { api, attempt, esc, toast } from '../api.js';

export async function render(el) {
  const [s, health, auth] = await Promise.all([api('/api/settings'), api('/api/health'), api('/api/auth/status')]);
  el.innerHTML = `
    <div class="page-head"><div><h1>Configurações</h1>
      <p>Ficam salvas neste computador e valem para as próximas partidas.</p></div></div>
    <div class="grid two">
      <section class="card">
        <form id="f" class="stack">
          <div>
            <h3>Gravação</h3>
            <label class="row"><input type="radio" name="recording_mode" value="none"> Análise em tempo real sem salvar o vídeo</label>
            <label class="row"><input type="radio" name="recording_mode" value="record_full" disabled> Análise em tempo real salvando a partida completa <span class="tag">em breve</span></label>
            <label class="row"><input type="radio" name="recording_mode" value="record_then_analyze" disabled> Gravar e analisar depois <span class="tag">em breve</span></label>
          </div>
          <div>
            <h3>Revisão humana</h3>
            <label>Confiança mínima para pontuar automaticamente: <b id="thr-v"></b></label>
            <input type="range" name="review_threshold" min="0.5" max="0.99" step="0.01">
            <div class="help">Decisões automáticas abaixo deste valor vão para "Revisões pendentes" e não alteram o placar sozinhas.</div>
          </div>
          <div>
            <h3>Replay do lance</h3>
            <label class="row"><input type="checkbox" name="replay_enabled"> Guardar os últimos segundos da câmera e salvar o vídeo de cada decisão</label>
            <div class="help">Usa cerca de 30 MB de memória (720p). O replay aparece nas revisões e no histórico de pontos da tela Partida.</div>
          </div>
          <div>
            <h3>Transmissão para a interface</h3>
            <div class="fields">
              <div><label>FPS máximo da visualização</label><input type="number" name="stream_max_fps" min="5" max="60"></div>
              <div><label>Qualidade JPEG</label><input type="number" name="stream_jpeg_quality" min="40" max="95"></div>
            </div>
            <div class="help">Afeta só a visualização no navegador. A análise usa sempre os quadros originais da câmera.</div>
          </div>
          <div><button class="primary" type="submit">Salvar</button></div>
        </form>
      </section>
      <section class="card">
        <h2>Sobre</h2>
        <dl class="kv">
          <dt>Versão</dt><dd>${health.version}</dd>
          <dt>Fase</dt><dd>6 (parte 1) – senha do painel e replay do lance</dd>
          <dt>Processamento</dt><dd>100% local, sem APIs pagas</dd>
          <dt>Acesso</dt><dd>${health.local_only === true ? 'só este computador' : health.local_only === false ? 'aberto à rede local' : '—'}</dd>
        </dl>
        <p class="small muted">A arbitragem automática só foi medida na simulação. Nenhuma decisão
          automática deve ser considerada confiável antes da validação em quadras reais (Fase 5).</p>
      </section>
      <section class="card stack" id="access">
        <h2>Acesso ao painel</h2>
        <p class="small muted" id="acc-state"></p>
        <form id="pwf" class="stack">
          <div class="fields">
            <div id="cur-wrap"><label for="cur">Senha atual</label><input id="cur" type="password" autocomplete="current-password"></div>
            <div><label for="npw">Nova senha (12 ou mais para usar pela internet)</label><input id="npw" type="password" autocomplete="new-password" minlength="6"></div>
            <div><label for="npw2">Repita a nova senha</label><input id="npw2" type="password" autocomplete="new-password" minlength="6"></div>
          </div>
          <div class="row"><button class="primary" type="submit" id="pw-save"></button>
            <button class="ghost danger" type="button" id="pw-remove">Remover senha</button></div>
        </form>
        <p class="help">Esqueceu a senha? No computador do sistema, rode <code>python -m beach_referee --clear-password</code>.</p>
      </section>
      <section class="card stack" id="users">
        <h2>Contas</h2>
        <label class="inl"><input type="checkbox" id="reg-open"> Qualquer pessoa com o endereço pode criar conta</label>
        <div class="scroll-x" id="user-list"></div>
        <p class="help">Contas criam partidas e veem só as próprias. Câmera, quadra e configurações continuam só com o administrador. Acesso de reserva: usuário <code>Lucaswenglarek</code> com a senha do painel.</p>
      </section>
    </div>`;
  const f = el.querySelector('#f');
  const radio = f.querySelector(`input[name=recording_mode][value="${s.recording_mode}"]`);
  if (radio) radio.checked = true;
  f.review_threshold.value = s.review_threshold;
  f.stream_max_fps.value = s.stream_max_fps;
  f.stream_jpeg_quality.value = s.stream_jpeg_quality;
  f.replay_enabled.checked = s.replay_enabled !== false;

  // ----- contas
  const list = el.querySelector('#user-list');
  const reg = el.querySelector('#reg-open');
  const paintUsers = (r) => {
    if (!r) return;
    reg.checked = r.registration_open;
    reg.disabled = !auth.enabled;
    list.innerHTML = !auth.enabled ? '<p class="small muted">Defina a senha do painel para liberar as contas.</p>'
      : !r.users.length ? '<p class="small muted">Ninguém criou conta ainda.</p>'
        : `<table><tbody>${r.users.map(u => `<tr><td>${esc(u.name)}<div class="small muted">${esc(u.username)}${u.admin ? ' · administrador' : ''}${u.blocked ? ' · bloqueada' : ''}</div></td>
          <td><div class="row" style="justify-content:flex-end;gap:4px;flex-wrap:wrap">
            <button class="small" data-act="${u.admin ? 'unadmin' : 'admin'}" data-id="${u.id}" data-name="${esc(u.username)}">${u.admin ? 'Tirar adm' : 'Tornar adm'}</button>
            <button class="small" data-act="pw" data-id="${u.id}" data-name="${esc(u.username)}">Nova senha</button>
            <button class="small" data-act="${u.blocked ? 'unblock' : 'block'}" data-id="${u.id}">${u.blocked ? 'Desbloquear' : 'Bloquear'}</button>
            <button class="small ghost danger" data-act="del" data-id="${u.id}" data-name="${esc(u.username)}">Excluir</button></div></td></tr>`).join('')}</tbody></table>`;
  };
  paintUsers(await api('/api/users').catch(() => null));
  reg.addEventListener('change', async () => {
    const r = await attempt(() => api('/api/users/registration', { method: 'PUT', body: { open: reg.checked } }), 'Cadastro atualizado');
    if (r) paintUsers(r); else reg.checked = !reg.checked;
  });
  list.addEventListener('click', async (e) => {
    const b = e.target.closest('[data-act]');
    if (!b) return;
    const { act, id, name } = b.dataset;
    let opts = { method: 'PUT', body: { blocked: act === 'block' } };
    if (act === 'pw') {
      const password = prompt(`Nova senha para ${name} (8 caracteres ou mais; 12 para administrador):`);
      if (!password) return;
      opts = { method: 'PUT', body: { password } };
    } else if (act === 'admin') {
      if (!confirm(`Tornar ${name} administrador? Essa conta passa a mexer em tudo: câmera, configurações, contas e partidas de todos.`)) return;
      opts = { method: 'PUT', body: { admin: true } };
    } else if (act === 'unadmin') {
      opts = { method: 'PUT', body: { admin: false } };
    } else if (act === 'del') {
      if (!confirm(`Excluir a conta ${name}? As partidas e os vídeos dela também são apagados. Não dá para desfazer.`)) return;
      opts = { method: 'DELETE' };
    }
    paintUsers(await attempt(() => api(`/api/users/${id}`, opts), 'Conta atualizada'));
  });

  // ----- senha
  const paintAuth = (a) => {
    el.querySelector('#acc-state').innerHTML = a.enabled
      ? '<b style="color:var(--ok)">Senha ativa.</b> Quem abrir o endereço precisa entrar com a senha. Trocar a senha encerra as outras sessões.'
      : health.local_only
        ? '<b>Sem senha.</b> O servidor só aceita conexões deste computador, então a senha é opcional. Defina uma antes de abrir o painel à rede (<code>--lan</code>).'
        : '<b style="color:var(--warn)">Sem senha.</b> Qualquer pessoa que alcance este endereço na rede consegue mudar o placar e as configurações. Defina uma senha antes de abrir o painel para outros aparelhos.';
    el.querySelector('#cur-wrap').hidden = !a.enabled;
    el.querySelector('#pw-remove').hidden = !a.enabled;
    el.querySelector('#pw-save').textContent = a.enabled ? 'Trocar senha' : 'Definir senha';
    document.getElementById('logout').hidden = !a.enabled;
  };
  paintAuth(auth);
  const pwf = el.querySelector('#pwf');
  pwf.addEventListener('submit', async (e) => {
    e.preventDefault();
    const [cur, n1, n2] = ['#cur', '#npw', '#npw2'].map(q => el.querySelector(q).value);
    if (n1 !== n2) { toast('As senhas novas não conferem', true); return; }
    const r = await attempt(() => api('/api/auth/password', { method: 'PUT', body: { current: cur, new: n1 } }), 'Senha salva');
    if (r) { pwf.reset(); paintAuth(r); }
  });
  el.querySelector('#pw-remove').addEventListener('click', async () => {
    const cur = el.querySelector('#cur').value;
    if (!cur) { toast('Digite a senha atual para remover', true); return; }
    if (!confirm('Remover a senha? O painel ficará aberto para quem acessar o endereço.')) return;
    const r = await attempt(() => api('/api/auth/password/remove', { method: 'POST', body: { current: cur } }), 'Senha removida');
    if (r) { pwf.reset(); paintAuth(r); }
  });
  const thr = () => { el.querySelector('#thr-v').textContent = Math.round(f.review_threshold.value * 100) + '%'; };
  f.review_threshold.oninput = thr; thr();
  f.addEventListener('submit', (e) => {
    e.preventDefault();
    attempt(() => api('/api/settings', {
      method: 'PUT',
      body: {
        recording_mode: f.querySelector('input[name=recording_mode]:checked')?.value || 'none',
        review_threshold: Number(f.review_threshold.value),
        stream_max_fps: Number(f.stream_max_fps.value),
        stream_jpeg_quality: Number(f.stream_jpeg_quality.value),
        replay_enabled: f.replay_enabled.checked,
      },
    }), 'Configurações salvas');
  });
}
