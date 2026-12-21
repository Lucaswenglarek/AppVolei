import { api, attempt, esc, store, toast } from '../api.js';

export async function render(el) {
  el.innerHTML = `
    <div class="match-layout">
      <section>
        <div class="video-wrap"><img id="live" alt="Vídeo com análise" src="/api/camera/stream.mjpg?overlay=true"></div>
        <p class="small muted" style="margin-top:8px">
          <span style="color:#ffd700">━</span> trajetória vista ·
          <span style="color:#ff00ff">━</span> prevista (bola escondida) ·
          <span style="color:#3cdc3c">◯</span> bola ·
          <span style="color:#00ffff">●</span> próxima posição ·
          <span style="color:#ff2828">●</span> mudança brusca (toque/ressalto) ·
          <span style="color:#a0a0a0">◯</span> candidatas ·
          marca no chão: <b style="color:#50c850">DENTRO</b> / <b style="color:#e63c3c">FORA</b> / <b style="color:#ffbe00">REVISAR</b></p>
        <section class="card" style="margin-top:12px">
          <div class="row"><h2 style="margin:0">Contatos com a areia</h2><span class="spacer"></span>
            <button class="small" id="refresh-ct" style="display:none"></button>
            <button class="small ghost danger" id="clear-ct">Apagar todos</button></div>
          <p class="small muted">Cada quique detectado, com o ponto estimado na quadra. Os de confiança baixa ou colados
            na linha ficam marcados para conferir. Marcar o que realmente aconteceu não muda o placar: serve para medir a
            precisão do sistema.</p>
          <svg id="ct-court" viewBox="-3 -2.5 22 13" style="width:100%;max-width:640px;display:block;margin:8px auto;background:#c9b27c;border-radius:8px"></svg>
          <div class="row" style="margin-top:4px"><div id="ct-stats" class="small muted"></div><span class="spacer"></span>
            <div class="seg" id="ct-filter" role="group" aria-label="Filtrar contatos">
              <button data-f="all" class="on">Todos</button><button data-f="review">A conferir</button><button data-f="done">Conferidos</button></div></div>
          <div id="ct-list" style="margin-top:4px"></div>
        </section>
        <section class="card" style="margin-top:12px">
          <div class="row"><h2 style="margin:0">Trajetórias registradas</h2><span class="spacer"></span>
            <button class="small" id="refresh-traj" style="display:none"></button>
            <button class="small ghost danger" id="clear-traj">Apagar todas</button></div>
          <div id="traj" class="small" style="margin-top:10px"></div>
          <svg id="traj-plot" viewBox="0 0 1280 720" style="width:100%;margin-top:10px;background:#0b1118;border-radius:8px;display:none"></svg>
        </section>
      </section>
      <section class="stack">
        <div class="card">
          <div class="row"><h2 style="margin:0">Análise automática</h2><span class="spacer"></span>
            <label class="row" style="margin:0"><input type="checkbox" id="enabled"> Ativa</label></div>
          <p class="small muted">Detecta e rastreia a bola e os contatos com a areia. Ainda <b>não</b> marca pontos.</p>
          <dl class="kv" id="stats"></dl>
          <div id="warn" class="issues"></div>
        </div>
        <div class="card">
          <h2>Bola</h2>
          <dl class="kv" id="ball"></dl>
        </div>
        <div class="card">
          <h2>Gravar clipes</h2>
          <p class="small muted">Grava os quadros originais da câmera para montar o conjunto de dados
            de treino ou reanalisar depois.</p>
          <div class="fields">
            <div><label>Rótulo (opcional)</label><input id="clip-label" maxlength="40" placeholder="ex.: saque-sol-forte"></div>
            <div><label>Duração máx. (s)</label><input id="clip-max" type="number" value="120" min="1" max="3600"></div>
          </div>
          <div class="row" style="margin-top:10px"><button class="primary" id="rec">● Gravar</button>
            <span id="rec-status" class="small muted"></span></div>
          <div id="clips" class="small" style="margin-top:10px"></div>
        </div>
        <div class="card">
          <h2>Detector</h2>
          <div class="field"><label>Tipo</label><select id="det">
            <option value="classic">Clássico (subtração de fundo + formato)</option>
            <option value="onnx">Rede neural YOLO (arquivo .onnx)</option></select></div>
          <div id="onnx-fields">
            <div class="field"><label>Caminho do modelo .onnx</label><input id="onnx-path" placeholder="C:\\modelos\\bola.onnx"></div>
            <div class="fields">
              <div><label>Classe</label><input id="onnx-class" type="number" min="0" value="32"></div>
              <div><label>Confiança mínima</label><input id="onnx-conf" type="number" step="0.05" min="0.05" max="0.95" value="0.25"></div>
            </div>
            <p class="help">32 = "sports ball" do YOLO pré-treinado (COCO). Requer <code>pip install -e ".[onnx]"</code>.</p>
          </div>
          <label class="row"><input type="checkbox" id="cands"> Mostrar candidatas no vídeo</label>
          <div class="row" style="margin-top:10px"><button id="apply-det">Aplicar</button>
            <button class="ghost" id="reset">Reiniciar análise</button></div>
        </div>
      </section>
    </div>`;

  const $ = s => el.querySelector(s);
  let settingsLoaded = false;

  const paint = () => {
    const v = store.vision;
    if (!v) return;
    $('#enabled').checked = v.enabled;
    if (!settingsLoaded) {
      settingsLoaded = true;
      $('#det').value = v.settings.detector || 'classic';
      $('#onnx-path').value = v.settings.onnx_model_path || '';
      $('#onnx-class').value = v.settings.onnx_class_id ?? 32;
      $('#onnx-conf').value = v.settings.onnx_confidence ?? 0.25;
      $('#cands').checked = v.settings.show_candidates !== false;
      syncDet();
    }
    $('#stats').innerHTML = `
      <dt>Detector</dt><dd>${esc(v.detector)}</dd>
      <dt>Quadros analisados</dt><dd>${v.processed} (${v.processing_fps} fps)</dd>
      <dt>Tempo por quadro</dt><dd>${v.processing_ms} ms</dd>
      <dt>Latência</dt><dd>${v.latency_ms} ms</dd>
      <dt>Descartados</dt><dd>${v.dropped} (${(v.drop_rate * 100).toFixed(1)}%)</dd>
      <dt>Quadros com candidatas</dt><dd>${Math.round(v.frames_with_candidates * 100)}%</dd>
      <dt>Raio esperado da bola</dt><dd>${v.radius_range ? v.radius_range.join(' – ') + ' px (pela quadra)' : 'padrão (configure a quadra)'}</dd>
      <dt>Trajetórias registradas</dt><dd>${v.trajectories}</dd>
      <dt>Câmera 3D</dt><dd>${v.camera_3d ? '<span style="color:var(--ok)">estimada pela quadra</span>' : '<span class="muted">sem (só homografia)</span>'}</dd>
      <dt>Contatos</dt><dd>${v.contacts ? `${v.contacts.total} · ${v.contacts.needs_review} a revisar` : '—'}</dd>`;
    $('#warn').innerHTML = [
      v.warning,
      v.dropped && v.drop_rate > 0.05 ? 'Análise mais lenta que a câmera: quadros estão sendo descartados.' : null,
    ].filter(Boolean).map(w => `<li>${esc(w)}</li>`).join('');
    const t = v.track;
    $('#ball').innerHTML = t ? `
      <dt>Estado</dt><dd>${t.status === 'coasting' ? '<span style="color:#ff00ff">escondida (posição prevista)</span>' : '<span style="color:var(--ok)">rastreando</span>'}</dd>
      <dt>Trajetória</dt><dd>#${t.track_id} · ${t.points} pontos</dd>
      <dt>Posição</dt><dd>${t.position ? t.position.join(', ') + ' px' : '—'}</dd>
      <dt>Velocidade</dt><dd>${t.speed_px_s} px/s</dd>
      <dt>Direção</dt><dd>${t.direction_deg != null ? t.direction_deg + '°' : '—'}</dd>`
      : `<dt>Estado</dt><dd class="muted">${v.enabled ? 'procurando a bola...' : 'análise desligada'}</dd>`;
    const c = v.clip;
    $('#rec').textContent = c.active ? '■ Parar' : '● Gravar';
    $('#rec').classList.toggle('danger', c.active);
    $('#rec-status').textContent = c.active ? `gravando ${c.seconds}s / ${c.max_seconds}s · ${c.frames} quadros${c.dropped ? ` · ${c.dropped} descartados` : ''}` : '';
    if (lastClipActive && !c.active) loadClips();
    lastClipActive = c.active;
  };
  let lastClipActive = false;

  const syncDet = () => { $('#onnx-fields').style.display = $('#det').value === 'onnx' ? '' : 'none'; };
  $('#det').onchange = syncDet;

  $('#enabled').onchange = (e) => attempt(() => api('/api/vision/enable', { method: 'POST', body: { enabled: e.target.checked } }));
  $('#apply-det').onclick = async () => {
    const r = await attempt(() => api('/api/vision/config', {
      method: 'PUT',
      body: {
        detector: $('#det').value, onnx_model_path: $('#onnx-path').value.trim(),
        onnx_class_id: Number($('#onnx-class').value), onnx_confidence: Number($('#onnx-conf').value),
        show_candidates: $('#cands').checked,
      },
    }));
    if (r) { store.vision = r; store.emit('vision'); toast(r.warning || 'Detector aplicado', !!r.warning); }
  };
  $('#cands').onchange = () => attempt(() => api('/api/vision/config', { method: 'PUT', body: { show_candidates: $('#cands').checked } }));
  $('#reset').onclick = () => attempt(() => api('/api/vision/reset', { method: 'POST' }), 'Análise reiniciada');

  $('#rec').onclick = async () => {
    if (store.vision?.clip?.active) {
      const r = await attempt(() => api('/api/clips/stop', { method: 'POST' }));
      if (r) { toast(`Clipe salvo: ${r.name}`); loadClips(); }
    } else {
      await attempt(() => api('/api/clips/start', { method: 'POST', body: { label: $('#clip-label').value, max_seconds: Number($('#clip-max').value) || 120 } }), 'Gravando...');
    }
  };

  const loadClips = async () => {
    const r = await api('/api/clips');
    $('#clips').innerHTML = r.clips.length ? r.clips.map(c => `
      <div class="row" style="padding:5px 0;border-bottom:1px solid var(--border)">
        <span>${esc(c.name)}<br><span class="muted">${c.duration_s}s · ${c.size ? c.size.join('×') : ''} · ${(c.bytes / 1e6).toFixed(1)} MB</span></span>
        <span class="spacer"></span>
        <button class="small" data-analyze="${esc(c.name)}">Analisar</button>
        <a class="btn small" href="/api/clips/${encodeURIComponent(c.name)}/video">Baixar</a>
        <button class="small ghost danger" data-del="${esc(c.name)}">Excluir</button>
      </div>`).join('') : '<span class="muted">Nenhum clipe gravado.</span>';
  };
  $('#clips').addEventListener('click', async (e) => {
    const b = e.target.closest('button');
    if (!b) return;
    if (b.dataset.analyze) {
      await attempt(() => api(`/api/clips/${encodeURIComponent(b.dataset.analyze)}/analyze`, { method: 'POST' }),
        'Reproduzindo o clipe como câmera. Para voltar à câmera ao vivo, reconecte em "Câmera".');
    } else if (b.dataset.del && confirm(`Excluir o clipe ${b.dataset.del}?`)) {
      await attempt(() => api(`/api/clips/${encodeURIComponent(b.dataset.del)}`, { method: 'DELETE' }));
      loadClips();
    }
  });

  const loadTraj = async () => {
    const items = await api('/api/vision/trajectories?limit=30');
    $('#traj').innerHTML = items.length ? `<div style="overflow-x:auto"><table><thead><tr><th>Quando</th><th>Duração</th><th>Pontos (vistos/previstos)</th><th>Manobras</th><th>Vel.&nbsp;máx.</th><th></th></tr></thead><tbody>
      ${items.map(t => `<tr>
        <td>${new Date(t.created_at).toLocaleTimeString('pt-BR')}</td>
        <td>${t.duration_s.toFixed(2)} s</td>
        <td>${t.n_measured} / ${t.n_predicted}</td>
        <td>${t.n_maneuvers}</td>
        <td style="white-space:nowrap">${Math.round(t.max_speed_px_s)} px/s</td>
        <td class="row" style="justify-content:flex-end"><button class="small" data-plot="${t.id}">Ver</button>
          <a class="btn small" href="/api/vision/trajectories/${encodeURIComponent(t.id)}/csv">CSV</a></td></tr>`).join('')}
      </tbody></table></div>` : '<span class="muted">Nenhuma trajetória ainda. Elas aparecem quando a bola é rastreada.</span>';
  };
  $('#traj').addEventListener('click', async (e) => {
    const b = e.target.closest('button[data-plot]');
    if (!b) return;
    const rec = await attempt(() => api(`/api/vision/trajectories/${encodeURIComponent(b.dataset.plot)}`));
    if (!rec) return;
    const svg = $('#traj-plot');
    const [w, h] = rec.frame_size || [1280, 720];
    svg.setAttribute('viewBox', `0 0 ${w} ${h}`);
    const pts = rec.points;
    const segs = [];
    for (let i = 1; i < pts.length; i++) {
      const a = pts[i - 1], c = pts[i];
      segs.push(`<line x1="${a.x}" y1="${a.y}" x2="${c.x}" y2="${c.y}" stroke="${c.measured ? '#ffd700' : '#ff00ff'}" stroke-width="${w / 400}"/>`);
    }
    const man = pts.filter(p => p.maneuver).map(p => `<circle cx="${p.x}" cy="${p.y}" r="${w / 160}" fill="#ff2828"/>`);
    svg.innerHTML = `<image href="/api/camera/snapshot.jpg?t=${Date.now()}" width="${w}" height="${h}" opacity="0.35"/>${segs.join('')}${man.join('')}`;
    svg.style.display = '';
  });
  $('#clear-traj').onclick = async () => {
    if (!confirm('Apagar todas as trajetórias registradas?')) return;
    await attempt(() => api('/api/vision/trajectories', { method: 'DELETE' }));
    $('#traj-plot').style.display = 'none';
    shownCount = store.vision?.trajectories ?? 0;
    refreshBtn.style.display = 'none';
    loadTraj();
  };

  // ------------------------------------------------------------ contatos
  const CALL = {
    in: ['DENTRO', '#2f9e44'], out: ['FORA', '#e03131'], review: ['REVISAR', '#f08c00'],
  };
  const VERD = { in: 'dentro', out: 'fora', no_contact: 'não foi contato' };
  const kindOf = c => (c.needs_review && !c.verdict) ? 'review' : ((c.verdict === 'in' || c.verdict === 'out') ? c.verdict : (c.call?.call || 'review'));
  let contacts = [];
  const refreshCt = $('#refresh-ct');
  const paintCourt = () => {
    const pts = contacts.filter(c => c.court_point).map(c => {
      const [x, y] = c.court_point; const k = kindOf(c); const col = CALL[k][1];
      const unc = Math.max(0.05, c.uncertainty_m || 0.05);
      return `<g><circle cx="${x}" cy="${8 - y}" r="${unc}" fill="${col}" fill-opacity="0.18" stroke="${col}" stroke-width="0.03"/>
        <circle cx="${x}" cy="${8 - y}" r="0.105" fill="${col}" stroke="#fff" stroke-width="0.03"><title>${esc(CALL[k][0])} · ${Math.round(c.confidence * 100)}% · (${x.toFixed(2)}, ${y.toFixed(2)}) m</title></circle></g>`;
    });
    $('#ct-court').innerHTML = `
      <rect x="0" y="0" width="16" height="8" fill="none" stroke="#fff" stroke-width="0.05"/>
      <line x1="8" y1="-0.6" x2="8" y2="8.6" stroke="#333" stroke-width="0.08"/>
      <text x="8" y="10" font-size="0.55" text-anchor="middle" fill="#333">câmera (lado de baixo)</text>
      ${pts.join('')}`;
  };
  let listed = new Set();
  let ctFilter = 'all';
  $('#ct-filter').addEventListener('click', (e) => {
    const b = e.target.closest('button[data-f]');
    if (!b) return;
    ctFilter = b.dataset.f;
    $('#ct-filter').querySelectorAll('button').forEach(x => x.classList.toggle('on', x === b));
    loadContacts();
  });
  const loadContacts = async (renderList = true) => {
    const r = await api('/api/vision/contacts?limit=60');
    contacts = r.contacts;
    const s = r.stats;
    $('#ct-stats').textContent = s.total ? `${s.total} contatos · ${s.in} dentro · ${s.out} fora · ${s.needs_review} aguardando revisão · ${s.reviewed} revisados${s.agreement != null ? ` · acerto nos revisados: ${Math.round(s.agreement * 100)}%` : ''}` : '';
    paintCourt();
    if (!renderList) return;
    listed = new Set(contacts.map(c => c.id));
    refreshCt.style.display = 'none';
    const shown = contacts.filter(c => ctFilter === 'all' ? true
      : ctFilter === 'review' ? (c.needs_review && !c.verdict) : !!c.verdict);
    $('#ct-list').innerHTML = shown.length ? shown.map(c => {
      const k = kindOf(c); const [label, col] = CALL[k];
      const pt = c.court_point ? `(${c.court_point[0].toFixed(2)}; ${c.court_point[1].toFixed(2)}) m` : '—';
      const dist = c.call ? `${c.call.distance_to_boundary >= 0 ? 'dentro' : 'fora'} por ${Math.abs(c.call.distance_to_boundary * 100).toFixed(0)} cm` : '';
      const conf = Math.round(c.confidence * 100);
      const details = [c.observed ? 'quique visto' : 'quique estimado (bola sumiu)',
        c.height_m != null ? `altura ${Math.round(c.height_m * 100)} cm` : '',
        c.rebound != null ? `rebote ${Math.round(c.rebound * 100)}%` : ''].filter(Boolean).join(' · ');
      return `<div class="rev">
        <div class="rev-media">${c.snapshot
          ? `<a href="/api/vision/contacts/${encodeURIComponent(c.id)}/snapshot" target="_blank" title="Abrir a imagem"><img loading="lazy" src="/api/vision/contacts/${encodeURIComponent(c.id)}/snapshot" alt="Imagem do contato"></a>`
          : '<div class="rev-noimg">sem imagem</div>'}</div>
        <div class="rev-body">
          <div><b style="color:${col}">${label}</b> <span class="muted small">· ${new Date(c.logged_at).toLocaleTimeString('pt-BR')}</span></div>
          <div class="rev-conf"><span class="conf-bar"><span style="width:${conf}%;background:${col}"></span></span>
            <span class="muted small">confiança ${conf}%</span>
            ${(c.review_reasons || []).map(r => `<span class="tag">${esc(r)}</span>`).join(' ')}</div>
          <div class="small">${esc(pt)} · ${esc(dist)} · ±${Math.round((c.uncertainty_m || 0) * 100)} cm <span class="muted">· ${details}</span></div>
          ${c.decision ? `<div class="small">Arbitragem: ${esc(c.decision.reason)} → ${c.decision.team ? 'ponto ' + esc(c.decision.team) : 'lado ' + esc(c.decision.winner_side || 'indefinido')} <span class="muted">(${esc({ awarded: 'marcado no placar', review: 'em revisão', not_applied: 'não aplicado', duplicate: 'repetido', error: 'erro' }[c.decision.outcome] || c.decision.outcome)})</span></div>` : ''}
          <div class="row" style="gap:4px"><span class="small muted">O que aconteceu?</span>
            ${Object.entries(VERD).map(([v, t]) => `<button class="small ${c.verdict === v ? 'primary' : ''}" data-id="${esc(c.id)}" data-verdict="${v}">${t[0].toUpperCase() + t.slice(1)}</button>`).join('')}
            ${c.verdict ? `<button class="small ghost" data-id="${esc(c.id)}" data-verdict="">Desfazer</button>` : ''}</div>
        </div></div>`;
    }).join('') : `<div class="empty">${contacts.length
      ? `<b>Nada neste filtro</b>Entre os ${contacts.length} contatos mais recentes, nenhum ${ctFilter === 'review' ? 'falta conferir' : 'foi conferido ainda'}.`
      : '<b>Nenhum contato ainda</b>Eles aparecem quando a bola quica na areia.'}</div>`;
  };
  $('#ct-list').addEventListener('click', async (e) => {
    const b = e.target.closest('button[data-verdict]');
    if (!b) return;
    const r = await attempt(() => api(`/api/vision/contacts/${encodeURIComponent(b.dataset.id)}/verdict`, { method: 'PUT', body: { verdict: b.dataset.verdict || null } }));
    if (r) await loadContacts();
  });
  $('#clear-ct').onclick = async () => {
    if (!confirm('Apagar todos os contatos registrados (e as imagens)?')) return;
    await attempt(() => api('/api/vision/contacts', { method: 'DELETE' }));
    await loadContacts();
  };

  if (!store.vision) { store.vision = await api('/api/vision/status'); }
  paint();
  await Promise.all([loadClips(), loadTraj(), loadContacts()]);
  let ctShown = store.vision?.contacts?.version ?? 0;
  refreshCt.onclick = () => loadContacts();
  // A lista não se recria sozinha (os botões mudariam de lugar durante o clique):
  // mostra quantas trajetórias novas existem e atualiza quando o usuário pedir.
  let shownCount = store.vision?.trajectories ?? 0;
  const refreshBtn = $('#refresh-traj');
  refreshBtn.onclick = async () => { shownCount = store.vision?.trajectories ?? shownCount; refreshBtn.style.display = 'none'; await loadTraj(); };
  const off = store.on(k => {
    if (k !== 'vision') return;
    paint();
    const fresh = (store.vision.trajectories ?? 0) - shownCount;
    refreshBtn.style.display = fresh > 0 ? '' : 'none';
    refreshBtn.textContent = `↻ ${fresh} nova${fresh > 1 ? 's' : ''}`;
    const cv = store.vision.contacts;
    if (cv && cv.version !== ctShown) {
      // a quadra e os números atualizam sozinhos; a lista (com botões) só quando pedirem
      ctShown = cv.version;
      loadContacts(false).then(() => {
        const n = contacts.filter(c => !listed.has(c.id)).length;
        if (n && listed.size === 0) loadContacts();
        else if (n) { refreshCt.style.display = ''; refreshCt.textContent = `↻ ${n} novo${n > 1 ? 's' : ''}`; }
      }).catch(() => {});
    }
  });
  return () => { off(); $('#live').src = ''; };
}
