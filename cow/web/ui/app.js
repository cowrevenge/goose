// goose team chat. Talks ONLY to /api/* on this origin - there is no ACP here, no vLLM URL, no key.
// Streaming uses the backend's replayable job stream: if the connection drops (phone lock, refresh,
// flaky wifi) we re-attach with ?from=<last seq + 1> and keep going instead of losing the answer.
(() => {
  const $ = (id) => document.getElementById(id);
  const el = (tag, cls, text) => {
    const n = document.createElement(tag);
    if (cls) n.className = cls;
    if (text !== undefined) n.textContent = text;
    return n;
  };
  const state = { session: null, profile: null, job: null, seq: 0, es: null, agentNode: null };

  function fail(msg) { $('error').textContent = msg || ''; }

  async function api(path, opts) {
    const r = await fetch(path, Object.assign({ credentials: 'same-origin' }, opts || {}));
    const body = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(body.error || `${r.status} ${path}`);
    return body;
  }

  async function loadProfiles() {
    const d = await api('/api/profiles');
    const sel = $('profile');
    sel.innerHTML = '';
    for (const p of d.profiles) {
      const o = document.createElement('option');
      o.value = p.name;
      // A dead profile stays visible but greyed out, and the reason is in the title - the brief is
      // explicit that a silent fallback to another model is worse than telling the truth.
      o.textContent = p.available ? `${p.name} - ${p.hint}` : `${p.name} (down)`;
      o.disabled = !p.available;
      o.title = p.available ? (p.hint || '') : (p.reason || 'endpoint unreachable');
      sel.appendChild(o);
    }
    const want = d.profiles.find(p => p.name === d.default && p.available)
      || d.profiles.find(p => p.available);
    if (!want) {
      $('profileState').textContent = 'no model endpoint is reachable';
      $('send').disabled = true;
      return;
    }
    sel.value = want.name;
    state.profile = want.name;
    $('profileState').textContent = d.profiles.filter(p => !p.available).length
      ? `${d.profiles.filter(p => !p.available).length} profile(s) down` : '';
  }

  async function loadSessions() {
    const d = await api('/api/sessions');
    const ul = $('sessions');
    ul.innerHTML = '';
    for (const s of d.sessions) {
      const li = document.createElement('li');
      li.textContent = s.title || 'Untitled';
      li.setAttribute('aria-current', String(s.id === state.session));
      li.title = `${s.profile} - ${new Date(s.updated * 1000).toLocaleString()}`;
      li.onclick = () => { state.session = s.id; $('send').disabled = false; loadSessions();
                           $('log').innerHTML = ''; fail(''); };
      ul.appendChild(li);
    }
  }

  function ensureAgentNode() {
    if (state.agentNode) return state.agentNode;
    const wrap = el('div', 'msg agent');
    $('log').appendChild(wrap);
    state.agentNode = wrap;
    return wrap;
  }

  function renderUpdate(u) {
    if (!u || !u.sessionUpdate) return;
    const kind = u.sessionUpdate;
    if (kind === 'agent_message_chunk') {
      const node = ensureAgentNode();
      let pre = node.querySelector('pre.content');
      if (!pre) { pre = el('pre', 'content'); node.appendChild(pre); }
      // A thinking model can return content: null while it spends everything on reasoning. Tolerate it.
      pre.textContent += ((u.content || {}).text) || '';
    } else if (kind === 'agent_thought_chunk' || kind === 'agent_reasoning_chunk') {
      const node = ensureAgentNode();
      let d = node.querySelector('details.reasoning');
      if (!d) { d = el('details', 'reasoning'); d.appendChild(el('summary', null, 'Reasoning'));
                d.appendChild(el('pre')); node.insertBefore(d, node.firstChild); }
      d.querySelector('pre').textContent += ((u.content || {}).text) || '';
    } else if (kind === 'tool_call') {
      const node = ensureAgentNode();
      const card = el('div', 'tool');
      card.appendChild(el('b', null, u.title || u.toolCallId || 'tool'));
      const body = el('div');
      body.textContent = JSON.stringify(u.rawInput || u.input || {}).slice(0, 400);
      card.appendChild(body);
      if (u.status) card.appendChild(el('div', 'state', u.status));
      node.appendChild(card);
    } else if (kind === 'tool_call_update') {
      const node = ensureAgentNode();
      const card = el('div', 'tool');
      card.appendChild(el('b', null, 'result'));
      card.appendChild(el('div', null, JSON.stringify(u.content || u.rawOutput || {}).slice(0, 400)));
      node.appendChild(card);
    } else if (kind === 'plan') {
      const node = ensureAgentNode();
      const card = el('div', 'tool');
      card.appendChild(el('b', null, 'plan'));
      (u.entries || []).forEach(e => card.appendChild(el('div', null, `- ${e.title || e.content || ''} (${e.status || ''})`)));
      node.appendChild(card);
    } else if (kind === 'permission_request') {
      // Approve/deny cards; nobody auto-approves by default (brief).
      const card = el('div', 'perm');
      card.appendChild(el('b', null, 'Permission needed'));
      const tc = u.toolCall || {};
      card.appendChild(el('div', null, `${tc.title || tc.toolCallId || 'tool call'}`));
      card.appendChild(el('div', 'state', JSON.stringify(tc.rawInput || {}).slice(0, 300)));
      const opts = el('div', 'opts');
      (u.options || []).forEach(o => {
        const b = el('button', null, o.name || o.optionId);
        b.onclick = async () => {
          b.disabled = true;
          try { await api(`/api/sessions/${state.session}/permission`,
                          { method: 'POST', headers: { 'Content-Type': 'application/json' },
                            body: JSON.stringify({ request_id: u.requestId, option_id: o.optionId }) });
            card.appendChild(el('div', 'state', `answered: ${o.name || o.optionId}`));
          } catch (e) { fail(String(e.message || e)); }
        };
        opts.appendChild(b);
      });
      card.appendChild(opts);
      ensureAgentNode().appendChild(card);
    }
  }

  function attach(jobId) {
    if (state.es) state.es.close();
    state.job = jobId;
    state.seq = 0;
    $('stop').disabled = false;
    const open = () => {
      const es = new EventSource(`/api/jobs/${jobId}/stream?from=${state.seq}`,
                                 { withCredentials: true });
      state.es = es;
      es.onmessage = (ev) => {
        let o;
        try { o = JSON.parse(ev.data); } catch { return; }
        if (typeof o.seq === 'number') state.seq = o.seq + 1;   // re-attach point
        if (o.event === 'done') { es.close(); $('stop').disabled = true;
                                  if (o.error) fail(`the model run ended: ${o.error}`);
                                  loadSessions(); return; }
        if (o.event === 'result') { if (o.error) fail(o.error.message || 'error'); return; }
        renderUpdate(o.update);
      };
      // A dropped stream is expected on phones. Re-attach and replay rather than lose the turn.
      es.onerror = () => { es.close(); if (state.job === jobId) setTimeout(open, 800); };
    };
    open();
  }

  $('new').onclick = async () => {
    fail('');
    try {
      const d = await api('/api/sessions', { method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ profile: $('profile').value }) });
      state.session = d.session_id;
      state.agentNode = null;
      $('log').innerHTML = '';
      $('send').disabled = false;
      loadSessions();
    } catch (e) { fail(String(e.message || e)); }   // "profile X is down; pick another" lands here
  };

  $('composer').onsubmit = async (ev) => {
    ev.preventDefault();
    const text = $('text').value.trim();
    if (!text || !state.session) return;
    $('log').appendChild(el('div', 'msg user', text));
    $('text').value = '';
    state.agentNode = null;
    fail('');
    try {
      const d = await api(`/api/sessions/${state.session}/prompt`,
                          { method: 'POST', headers: { 'Content-Type': 'application/json' },
                            body: JSON.stringify({ text }) });
      attach(d.job_id);
    } catch (e) { fail(String(e.message || e)); }
  };

  $('stop').onclick = async () => {
    if (!state.job) return;
    try { await api(`/api/jobs/${state.job}/stop`, { method: 'POST' }); } catch (e) { fail(String(e.message || e)); }
  };

  $('profile').onchange = () => { state.profile = $('profile').value; state.session = null;
                                  $('send').disabled = true; };

  api('/whoami').then(d => { $('who').textContent = d.user ? `signed in: ${d.user}` : 'not signed in'; })
                 .catch(() => { $('who').textContent = 'not signed in'; });
  loadProfiles().catch(e => fail(String(e.message || e)));
})();
