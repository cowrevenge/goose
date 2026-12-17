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
                           $('log').innerHTML = ''; state.agentNode = null; fail('');
                           loadMessages(s.id); reattach(s.id); };
      ul.appendChild(li);
    }
  }

  // History comes from goose (session/load), not from a table of ours - so an F5 or a phone locking
  // restores the transcript, and the backend stays the only place that knows ACP.
  async function loadMessages(sid) {
    try {
      const d = await api(`/api/sessions/${sid}/messages`);
      for (const u of d.updates || []) {
        if (u.sessionUpdate === 'user_message_chunk') {
          state.agentNode = null;
          $('log').appendChild(el('div', 'msg user', ((u.content || {}).text) || ''));
        } else {
          renderUpdate(u);
        }
      }
    } catch (e) { fail(`could not load this chat: ${e.message || e}`); }
  }

  // Re-attach to work already in flight (a reload must not orphan a running generation).
  async function reattach(sid) {
    try {
      const d = await api(`/api/sessions/${sid}/jobs`);
      for (const j of d.jobs || []) attach(j.job_id);
    } catch (e) { /* no jobs is the normal case */ }
  }

  // Minimal markdown for streamed answers: escape first, then fenced code, bold, inline code. It is
  // re-rendered from the accumulated raw text on every chunk, so a half-fenced block cannot leave the
  // page with a broken <pre>. Copy buttons are added after each render.
  function esc(s) {
    return String(s).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
  }
  function mdToHtml(raw) {
    const parts = String(raw).split('```');
    let html = '';
    for (let i = 0; i < parts.length; i++) {
      if (i % 2 === 1) {                                   // code fence
        const nl = parts[i].indexOf('\n');
        const lang = nl > -1 ? parts[i].slice(0, nl).trim() : '';
        const code = nl > -1 ? parts[i].slice(nl + 1) : parts[i];
        html += `<pre class="code" data-lang="${esc(lang)}"><code>${esc(code)}</code>`
              + `<button class="copy" type="button">copy</button></pre>`;
      } else {
        html += esc(parts[i])
          .replace(/\*\*([^*\n]+)\*\*/g, '<b>$1</b>')
          .replace(/`([^`\n]+)`/g, '<code>$1</code>')
          .replace(/\n/g, '<br>');
      }
    }
    return html;
  }
  function wireCopy(node) {
    node.querySelectorAll('pre.code .copy').forEach(b => {
      if (b.dataset.wired) return;
      b.dataset.wired = '1';
      b.onclick = () => {
        const text = b.parentElement.querySelector('code').innerText;
        navigator.clipboard.writeText(text).then(() => { b.textContent = 'copied';
          setTimeout(() => { b.textContent = 'copy'; }, 1200); },
          () => { b.textContent = 'ctrl+c'; });
      };
    });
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
      let div = node.querySelector('div.content');
      if (!div) { div = el('div', 'content'); node.appendChild(div); }
      // A thinking model can return content: null while it spends everything on reasoning. Tolerate it.
      div.dataset.raw = (div.dataset.raw || '') + (((u.content || {}).text) || '');
      div.innerHTML = mdToHtml(div.dataset.raw);
      wireCopy(div);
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
        body: JSON.stringify({ profile: $('profile').value,
                               // The brief: no auto-approve by default. goose starts in `auto`, so we
                               // only ask for `approve` when the user opted in on this toggle.
                               mode: $('askmode').checked ? 'approve' : undefined }) });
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
  // Load the sidebar on a FRESH page too. The first version only refreshed it after New chat or a
  // finished turn, so a reload showed an empty list and staff would think their chats were gone - the
  // exact failure the reload arm above exists to catch.
  loadSessions().catch(e => fail(String(e.message || e)));
})();
