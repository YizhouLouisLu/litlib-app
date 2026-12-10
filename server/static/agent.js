/* 科研 Agent: one floating assistant shared by the project board and the library.
   Server: /api/ai/agent/{turn,continue,confirm} (litlib_agent.py). The model only proposes; writes need a click. */
(() => {
  'use strict';
  if (!window.LITLIB_AI_SECRET) return;
  const workspace = location.pathname.startsWith('/library') ? 'library' : 'projects';
  const mac = /Mac/i.test(navigator.platform);
  const DEFAULT_KEY = { code: 'KeyY', meta: mac, ctrl: !mac, alt: false, shift: true };
  const KEY_RE = /^(Key[A-Z]|Digit[0-9]|F(?:[1-9]|1[0-2]))$/;
  const read = (scope, k, d) => { try { const v = window[scope].getItem('litlib.ag.' + k); return v == null ? d : JSON.parse(v) } catch (_) { return d } };
  const save = (scope, k, v) => { try { window[scope].setItem('litlib.ag.' + k, JSON.stringify(v)) } catch (_) { } };
  const LABEL = { papers: '论文', projects: '项目', claims: '论证', subs: '子项', equations: '公式', manuscripts: '稿件', conventions: '约定', arxiv: '今日 arXiv' };
  const OP = { create: '新增', patch: '修改', delete: '删除', accept: '收录', append_next: '加待办' };
  const FIELD = { tags: '标签', depth: '阅读状态', projects: '所属项目', project: '项目', stage: '阶段', title: '标题', name: '名称', short: '简称',
    state: '状态', next: '待办', notes: '笔记', note: '备注', goal: '目标', status: '状态', key: '引用键', eprint: 'arXiv', authors: '作者', year: '年份' };
  const DEPTH = { unread: '未读', abstract: '读过摘要', read: '已读', eqcheck: '已核查公式', rederived: '已复现' };
  const SUGGEST = workspace === 'library'
    ? ['给还没有标签的论文建议标签', '库里和协变相空间有关的论文有哪些？', '今天 arXiv 里哪些值得读？', '把收件箱里的论文归入合适的项目']
    : ['这个项目下一步该做什么？', '列出卡在“推导”阶段的项目', '哪些论证还没有核查？', '给这个项目加一条待办「核对符号约定」'];
  const TYPE = { codex: '本机 CLI', gemini: '本机 CLI', agy: '本机 CLI', openai: 'API' };

  const saved = read('sessionStorage', 'chat', {}) || {};
  const newId = () => Date.now().toString(36) + Math.random().toString(36).slice(2, 10);
  let chatId = read('localStorage', 'current', '') || newId();   // the conversation that reopens with the app
  let keepHistory = read('localStorage', 'keep', true) !== false;
  let saveTimer = null, histOpen = false;
  let pos = read('localStorage', 'position', { x: 1, y: 1 }) || { x: 1, y: 1 };
  let hotkey = read('localStorage', 'hotkey', DEFAULT_KEY);
  if (hotkey && !KEY_RE.test(hotkey.code)) hotkey = DEFAULT_KEY;
  const consent = read('localStorage', 'consent', {}) || {};   // providerId -> {details:bool}
  let history = Array.isArray(saved.history) ? saved.history.slice(-80) : [];
  // the model last picked: this window's choice first, then the one remembered across restarts
  const lastPick = read('localStorage', 'model', null) || {};
  const pick = typeof saved.provider === 'string' && saved.provider ? saved : lastPick;
  let selected = typeof pick.provider === 'string' ? pick.provider : '';
  let selectedModel = typeof pick.model === 'string' ? pick.model : '';   // per-turn model, e.g. a Codex model
  let models = [], presets = {}, aiOn = false, loaded = false;
  let busy = false, active = '', generation = 0, proposalBox = null, proposalData = null, continuation = false, jobProvider = '', t0 = 0, tick = null;
  let capturing = false, drag = null, skipClick = false;
  let $launch, $panel, $thread, $text, $send, $model, $state, $consent, $settings, $capture, $hint;

  const pause = ms => new Promise(r => setTimeout(r, ms));
  const clamp = (n, lo, hi) => Math.max(lo, Math.min(hi, n));
  const esc = s => String(s == null ? '' : s).replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[c]);
  async function api(path, opt = {}) {
    const headers = { 'X-Litlib': '1', 'X-Litlib-AI': window.LITLIB_AI_SECRET };
    if (opt.body !== undefined) headers['Content-Type'] = 'application/json';
    const r = await fetch(path, { method: opt.method || 'GET', headers, cache: 'no-store', body: opt.body === undefined ? undefined : JSON.stringify(opt.body) });
    let b = {}; try { b = await r.json() } catch (_) { }
    if (!r.ok) throw new Error(b.error || `HTTP ${r.status}`);
    return b;
  }
  const post = (p, body) => api('/api/ai/agent/' + p, { method: 'POST', body });
  const projectContext = () => { const m = location.hash.match(workspace === 'projects' ? /^#p-(.+)$/ : /^#proj-(.+)$/); try { return m ? decodeURIComponent(m[1]) : '' } catch (_) { return '' } };
  const refreshWorkspace = async () => { try { workspace === 'library' ? await window.LitLib?.pull(true) : await window.__pull?.() } catch (_) { } };
  function persist() {
    save('localStorage', 'current', chatId);
    save('localStorage', 'pending', proposalData ? { chatId, proposal: proposalData } : null);
    save('sessionStorage', 'chat', { chatId, history: history.slice(-80), provider: selected, model: selectedModel, open: $panel && !$panel.hidden, proposal: proposalData, job: active, continuation, jobProvider });
  }

  /* ---------- light markdown for replies (escaped first) ---------- */
  function md(text) {
    const lines = esc(text).split('\n'); let out = '', list = null;
    const inline = s => s.replace(/`([^`]+)`/g, '<code>$1</code>').replace(/\*\*([^*]+)\*\*/g, '<b>$1</b>');
    const close = () => { if (list) { out += `</${list}>`; list = null } };
    for (const ln of lines) {
      let m;
      if ((m = ln.match(/^\s*[-*•]\s+(.*)$/))) { if (list !== 'ul') { close(); out += '<ul>'; list = 'ul' } out += `<li>${inline(m[1])}</li>` }
      else if ((m = ln.match(/^\s*\d+[.)、]\s+(.*)$/))) { if (list !== 'ol') { close(); out += '<ol>'; list = 'ol' } out += `<li>${inline(m[1])}</li>` }
      else if (!ln.trim()) { close(); out += '<div class="ag-gap"></div>' }
      else { close(); out += `<p>${inline(ln)}</p>` }
    }
    close(); return out;
  }
  function typeset(node) {
    const M = window.MathJax; if (!M || !M.typesetPromise || !/\$|\\\(/.test(node.textContent)) return;
    M.typesetPromise([node]).catch(() => { });
  }

  /* ---------- thread ---------- */
  function drawMessage(m) {
    const row = document.createElement('div');
    row.className = 'ag-msg ' + (m.role === 'user' ? 'me' : 'it') + (m.kind ? ' ' + m.kind : '');
    row.innerHTML = m.role === 'user' ? `<div class="ag-bubble">${esc(m.text).replace(/\n/g, '<br>')}</div>` : `<div class="ag-bubble">${md(m.text)}</div>`;
    if (m.kind === 'error' && m.retry) {
      const b = document.createElement('button'); b.type = 'button'; b.className = 'ag-link'; b.textContent = '重试';
      b.onclick = () => { if (!busy) { row.remove(); history = history.filter(x => x !== m); send(m.retry) } };
      row.querySelector('.ag-bubble').append(b);
    }
    $thread.append(row); typeset(row); scrollDown();
  }
  function addMessage(role, text, kind, retry) {
    if (!text) return; const m = { role, text: String(text).slice(0, 6000) }; if (kind) m.kind = kind; if (retry) m.retry = retry;
    history.push(m); if (history.length > 80) history.shift();
    if ($thread.querySelector('.ag-empty')) $thread.replaceChildren();
    drawMessage(m); persist(); saveChat();
  }
  /* ---------- conversation history (saved in the current database, not in JSON exports) ---------- */
  function saveChat() {
    if (!keepHistory || !history.some(m => m.role === 'user')) return;
    clearTimeout(saveTimer);
    saveTimer = setTimeout(() => post('save', { id: chatId, messages: history, workspace }).catch(() => { }), 500);
  }
  function showChat(id, messages) {
    if (busy) stopWork();
    chatId = id; history = (messages || []).slice(-80); clearProposal();
    $thread.replaceChildren(); if (history.length) history.forEach(drawMessage); else drawEmpty();
    persist(); scrollDown();
  }
  async function restoreChat() {   // a fresh window (e.g. after reopening the app) continues the last conversation
    if (!keepHistory || history.length) return;
    try {
      const c = await post('chat', { id: chatId }); if (history.length || !c.messages || !c.messages.length) return;
      const pend = read('localStorage', 'pending', null);
      showChat(c.id, c.messages);
      if (pend && pend.chatId === c.id && pend.proposal && Array.isArray(pend.proposal.changes)) preview(pend.proposal);
    } catch (_) { }
  }
  const ago = t => { const d = (Date.now() / 1000 - t); if (d < 60) return '刚刚'; if (d < 3600) return Math.floor(d / 60) + ' 分钟前'; if (d < 86400) return Math.floor(d / 3600) + ' 小时前';
    const x = new Date(t * 1000); return d < 7 * 86400 ? Math.floor(d / 86400) + ' 天前' : `${x.getMonth() + 1} 月 ${x.getDate()} 日` };
  async function toggleHistory(v = !histOpen) {
    histOpen = v; const box = $panel.querySelector('.ag-history'); box.hidden = !v;
    $panel.querySelector('[data-ag="history"]').setAttribute('aria-expanded', String(v)); $panel.classList.toggle('ag-hist-on', v);
    if (!v) return;
    box.innerHTML = '<div class="ag-hist-h"><b>对话历史</b><button type="button" class="ag-link" data-ag="hclose">返回</button></div><div class="ag-hist-l">读取中…</div>';
    let list = [];
    try { list = (await post('chats', {})).chats || [] } catch (e) { box.querySelector('.ag-hist-l').textContent = e.message; return }
    const l = box.querySelector('.ag-hist-l');
    if (!keepHistory) l.insertAdjacentHTML('beforebegin', '<p class="ag-hist-off">已关闭保存历史；在设置里可以重新打开。</p>');
    l.innerHTML = list.length ? list.map(c => `<div class="ag-hist-i${c.id === chatId ? ' on' : ''}" data-id="${esc(c.id)}"><button type="button" class="ag-hist-open" data-ag="hopen" data-id="${esc(c.id)}"><span class="t">${esc(c.title || '新对话')}</span><span class="m">${c.workspace === 'projects' ? '项目台' : '文献库'} · ${c.n} 条 · ${ago(c.updated)}</span></button><button type="button" class="ag-ic ag-hist-x" data-ag="hdel" data-id="${esc(c.id)}" title="删除这段对话" aria-label="删除这段对话">×</button></div>`).join('')
      + '<button type="button" class="ag-link ag-hist-all" data-ag="hall">清空全部历史</button>' : '<p class="ag-hist-off">还没有保存的对话。</p>';
  }
  const scrollDown = () => requestAnimationFrame(() => { $thread.scrollTop = $thread.scrollHeight });
  function drawEmpty() {
    if (history.length || proposalBox) return;
    const box = document.createElement('div'); box.className = 'ag-empty';
    const noModel = loaded && (!aiOn || !models.length);
    box.innerHTML = `<div class="ag-hello">${noModel ? '先接上一个模型' : '想让我做什么？'}</div>
<p>${noModel ? '在「AI 模型」里打开 AI 功能，添加本机的 Codex CLI 或一个 API，就可以对话了。' : '我能查找和整理项目台、文献库里的内容。所有改动都会先给你预览，点确认后才写入。'}</p>
${noModel ? '<button type="button" class="ag-primary" data-ag="models">配置模型</button>' : `<div class="ag-chips">${SUGGEST.map(s => `<button type="button" data-ag="suggest">${esc(s)}</button>`).join('')}</div>`}
<details class="ag-tips"><summary>不经过模型的快捷指令</summary><ul>
<li><code>收录 2612.01234</code>：把今日 arXiv 里的论文收进文献库</li>
<li><code>给 Wald:1999wa 加标签「对象/拟局域荷」</code></li>
<li><code>把 Iyer:1994ys 归入项目「…」</code></li>
<li><code>给这个项目加待办「…」</code>、<code>把这个项目的阶段设为「写作」</code></li></ul></details>`;
    $thread.replaceChildren(box);
  }

  /* ---------- working state ---------- */
  function setBusy(v, label) {
    busy = v; $send.disabled = v || !$text.value.trim(); $panel.classList.toggle('ag-busy', v);
    clearInterval(tick); $state.hidden = !v;
    if (v) {
      t0 = Date.now(); const lab = $state.querySelector('.ag-state-t');
      const upd = () => { lab.textContent = `${label || '正在思考'} · ${Math.round((Date.now() - t0) / 1000)} 秒` };
      upd(); tick = setInterval(upd, 1000); $state.dataset.label = label || '';
    }
  }
  function setLabel(label) { if (busy) { $state.dataset.label = label; const lab = $state.querySelector('.ag-state-t'); lab.textContent = `${label} · ${Math.round((Date.now() - t0) / 1000)} 秒`; clearInterval(tick); tick = setInterval(() => { lab.textContent = `${label} · ${Math.round((Date.now() - t0) / 1000)} 秒` }, 1000) } }
  function stopWork() {
    if (!busy) return; const id = active; generation++; active = ''; continuation = false; setBusy(false); persist();
    if (id) api('/api/ai/jobs/' + id + '/cancel', { method: 'POST', body: {} }).catch(() => { });
    addMessage('agent', '已停止。', 'muted');
  }
  async function waitJob(id, g) {
    active = id; persist();
    while (g === generation) {
      const r = await api('/api/ai/jobs/' + id);
      if (r.status === 'done') return r.result;
      if (r.status === 'cancelled') return null;
      if (r.status === 'error') throw new Error(r.error || '模型没有返回结果');
      await pause(700);
    }
    return null;
  }

  /* ---------- models and consent ---------- */
  async function loadModels() {
    try {
      const d = await api('/api/ai/settings');
      aiOn = !!d.enabled; models = d.providers || []; presets = d.modelPresets || {}; loaded = true;
      const def = ((d.tasks || {}).library_agent || {}).provider;
      if (!models.some(p => p.id === selected)) selected = models.some(p => p.id === def) ? def : (models[0] || {}).id || '';
    } catch (e) { loaded = true; models = []; }
    paintModel(); paintConsent(); if (!history.length) drawEmpty(); persist();
  }
  function paintModel() {
    $model.replaceChildren();
    if (!aiOn || !models.length) { $model.add(new Option(aiOn ? '未配置模型' : 'AI 未打开', '')); $model.disabled = true; return }
    $model.disabled = false;
    const SEP = '\u0001';
    for (const p of models) {
      const list = presets[p.type];
      if (list && list.length) {
        const g = document.createElement('optgroup'); g.label = `${p.name || p.type}（${TYPE[p.type] || p.type}）`;
        for (const m of list) g.append(new Option(m.id ? m.label.split(' · ')[0] : (p.model ? `设置里的模型（${p.model}）` : 'Codex 推荐的默认模型'), p.id + SEP + m.id));
        if (p.model && !list.some(m => m.id === p.model)) g.append(new Option(p.model, p.id + SEP + p.model));
        $model.append(g);
      } else $model.add(new Option(`${p.name || p.model}（${TYPE[p.type] || p.type}）`, p.id + SEP));
    }
    const want = selected + SEP + selectedModel;
    $model.value = [...$model.options].some(o => o.value === want) ? want : (([...$model.options].find(o => o.value.startsWith(selected + SEP)) || $model.options[0]).value);
    [selected, selectedModel] = $model.value.split(SEP);
  }
  const modelName = () => { const p = models.find(x => x.id === selected); return p ? (p.name || p.model) + (selectedModel ? ' · ' + selectedModel : '') : '' };
  function paintConsent() {
    const c = consent[selected];
    if (!aiOn || !selected || c) { $consent.hidden = true; $send.textContent = ''; $send.innerHTML = SEND_ICON; $send.title = '发送（Enter）'; return }
    $consent.hidden = false;
    $consent.querySelector('.ag-consent-t').textContent = `发送前确认：你的消息，以及从项目台和文献库里匹配到的条目（题目、作者、标签、状态等），会发给「${modelName()}」。`;
    $send.innerHTML = '允许并发送'; $send.title = '同意上面的发送范围，并发送这条消息';
  }

  /* ---------- sending ---------- */
  function send(text) {
    if (busy) return; text = (text || '').trim(); if (!text) { $text.focus(); return }
    const explicit = /^(\/更新|\/新建|收入文献库|收录|把|将|给)/.test(text);
    if (!selected && !explicit) { addMessage('agent', '还没有可用的模型。点上方「配置模型」接上 Codex CLI 或一个 API。', 'error'); return }
    if (selected && !consent[selected]) { consent[selected] = { details: $consent.querySelector('input').checked }; save('localStorage', 'consent', consent); paintConsent() }
    const prev = history.filter(m => m.role === 'user' || (m.role === 'agent' && !m.kind)).slice(-8).map(m => ({ role: m.role, text: m.text }));
    clearProposal(); addMessage('user', text); $text.value = ''; grow();
    const c = consent[selected] || {};
    run(post('turn', { message: text, history: prev, provider: selected, model: selectedModel, share: !!selected, details: !!c.details, workspace, project: projectContext() }), false, selected, text);
  }
  async function run(start, resumed, provider, text) {
    const g = ++generation; continuation = resumed; jobProvider = provider;
    setBusy(true, resumed ? '正在补查' : '正在思考');
    try {
      let r = await start;
      if (r.job) r = await waitJob(r.job, g);
      if (!r || g !== generation) return;
      for (let round = 0; r.next && round < 3; round++) {   // the model may run up to three rounds of local queries before answering
        if (selected !== jobProvider) throw new Error('模型已切换，没有继续。');
        continuation = true; setLabel(round ? '再补查一次' : '正在补查项目和文献');
        if (r.reply) addMessage('agent', r.reply, 'muted');
        r = await waitJob((await post('continue', { next: r.next })).job, g);
        if (!r || g !== generation) return;
      }
      if (r.applied !== undefined) { addMessage('agent', r.reply || '已完成。', 'ok'); if (r.journal && window.LitUndo) LitUndo.show(r.journal, r.reply || '已完成'); await refreshWorkspace(); return }
      addMessage('agent', r.reply || (r.plan ? '我准备了下面这些改动，请确认。' : '没有需要改动的地方。'));
      if (r.plan && r.changes && r.changes.length) preview(r);
    } catch (e) {
      if (g === generation) addMessage('agent', friendly(e.message || String(e)), 'error', text);
    } finally {
      if (g === generation) { active = ''; continuation = false; setBusy(false); persist() }
    }
  }
  function friendly(msg) {
    if (/没有这个模型/.test(msg)) return '找不到所选的模型，可能已在「AI 模型」里删除。请在上方重新选择。';
    if (/秒内没有返回/.test(msg)) return msg + '。本机 CLI 每次都要重新启动，复杂请求可能更慢；可以把请求拆小一点再试。';
    return msg;
  }

  /* ---------- change preview ---------- */
  function val(k, v) {
    if (v === undefined || v === null || v === '') return '<i>空</i>';
    if (k === 'depth') return esc(DEPTH[v] || v);
    if (k === 'projects' && Array.isArray(v)) return v.length ? v.map(x => esc(projName(x))).join('、') : '<i>无</i>';
    if (k === 'next' && Array.isArray(v)) return esc(v.map(x => x && x.t).filter(Boolean).slice(-3).join('；'));
    if (Array.isArray(v)) return esc(v.join('、'));
    if (typeof v === 'object') return esc(JSON.stringify(v)).slice(0, 300);
    return esc(String(v)).slice(0, 300);
  }
  function projName(id) { const ps = window.LitLib?.projects || []; const p = ps.find(x => x.id === id); return p ? p.name : id }
  function preview(r) {
    const box = document.createElement('section'); box.className = 'ag-plan';
    const n = r.changes.length, many = n > 6, hasDelete = r.changes.some(x => x.op === 'delete');
    const rows = r.changes.map((x, i) => {
      let diff = '';
      if (x.op === 'delete') diff = '<div class="ag-d">这条记录会被删除</div>';
      else {
        const b = x.before || {}, a = x.after || {};
        const ks = [...new Set([...Object.keys(b), ...Object.keys(a)])].filter(k => k !== 'did').slice(0, 8);
        diff = ks.map(k => `<div class="ag-d"><span class="k">${esc(FIELD[k] || k)}</span>${x.op === 'create' || !(k in b) ? '' : `<span class="o">${val(k, b[k])}</span><span class="ar">→</span>`}<span class="n">${val(k, a[k])}</span></div>`).join('');
      }
      return `<li class="${many && i >= 5 ? 'ag-more' : ''}"><div class="ag-row"><span class="ag-op op-${esc(x.op)}">${esc(OP[x.op] || x.op)}</span><span class="ag-col">${esc(LABEL[x.collection] || x.collection)}</span><span class="ag-lab" title="${esc(x.id)}">${esc(x.label || x.id)}</span></div>${diff}</li>`;
    }).join('');
    box.innerHTML = `<div class="ag-plan-h"><b>待确认的改动</b><span>${n} 项</span></div><ul>${rows}</ul>
${many ? `<button type="button" class="ag-link" data-ag="more">展开其余 ${n - 5} 项</button>` : ''}
<p class="ag-plan-note">确认后一次写入；如果这期间文献库被改过，这批改动不会执行。</p>
<div class="ag-plan-b"><button type="button" class="${hasDelete ? 'ag-danger' : 'ag-primary'}" data-ag="apply">${hasDelete ? '确认（含删除）' : '确认执行'}</button><button type="button" class="ag-ghost" data-ag="drop">不执行</button></div>`;
    box.querySelector('[data-ag="more"]')?.addEventListener('click', e => { box.classList.add('ag-open'); e.target.remove() });
    box.querySelector('[data-ag="drop"]').onclick = () => { clearProposal(); addMessage('agent', '好的，这批改动不执行。', 'muted') };
    box.querySelector('[data-ag="apply"]').onclick = async ev => {
      if (busy) return; ev.target.disabled = true; setBusy(true, '正在写入');
      try {
        const d = await post('confirm', { plan: r.plan }); clearProposal();
        if (d.plan && d.changes && d.changes.length) { addMessage('agent', d.reply, 'muted'); preview(d) }   // library changed: confirm the fresh preview
        else { addMessage('agent', d.reply || '已写入。', 'ok'); if (d.journal && window.LitUndo) LitUndo.show(d.journal, d.reply || '已写入'); await refreshWorkspace() }
      }
      catch (e) { clearProposal(); addMessage('agent', '没有写入：' + e.message, 'error') }
      finally { setBusy(false) }
    };
    proposalBox = box; proposalData = r; $thread.append(box); scrollDown(); persist();
  }
  function clearProposal() { if (proposalBox) proposalBox.remove(); proposalBox = null; proposalData = null; persist() }

  /* ---------- placement, hotkey ---------- */
  const usable = () => ({ x: Math.max(1, innerWidth - $launch.offsetWidth - 28), y: Math.max(1, innerHeight - $launch.offsetHeight - 28) });
  function place() {
    const a = usable();
    $launch.style.left = `${14 + clamp(+pos.x || 0, 0, 1) * a.x}px`; $launch.style.top = `${14 + clamp(+pos.y || 0, 0, 1) * a.y}px`;
    if ($panel.hidden) return;
    const r = $launch.getBoundingClientRect(), w = $panel.offsetWidth, h = $panel.offsetHeight;
    let left = r.right - w, top = r.top - 12 - h;
    if (top < 12) top = r.bottom + 12 + h <= innerHeight - 12 ? r.bottom + 12 : 12;
    if (top === 12 && r.left - w - 12 >= 12) { left = r.left - w - 12; top = clamp(r.top + r.height - h, 12, innerHeight - h - 12) }
    $panel.style.left = `${clamp(left, 12, innerWidth - w - 12)}px`; $panel.style.top = `${clamp(top, 12, innerHeight - h - 12)}px`;
    $panel.style.transformOrigin = `${r.left + r.width / 2 - parseFloat($panel.style.left)}px ${r.top + r.height / 2 - parseFloat($panel.style.top)}px`;
  }
  const keyText = k => k ? [k.ctrl ? 'Ctrl' : '', k.alt ? (mac ? '⌥' : 'Alt') : '', k.shift ? (mac ? '⇧' : 'Shift') : '', k.meta ? (mac ? '⌘' : 'Win') : '', k.code.replace(/^(Key|Digit)/, '')].filter(Boolean).join(mac ? '' : '+') : '未设置';
  function paintKey() { $capture.textContent = capturing ? '请按下新的组合键…' : keyText(hotkey); $launch.title = `科研 Agent${hotkey ? '（' + keyText(hotkey) + '）' : ''} · 可拖动` }
  function setKey(k) { hotkey = k; capturing = false; save('localStorage', 'hotkey', k); paintKey() }
  function open(v, focus = true) {
    if (v === !$panel.hidden) return;
    $panel.hidden = !v; $launch.setAttribute('aria-expanded', String(v)); $launch.classList.toggle('on', v);
    if (v) { place(); $panel.classList.remove('ag-in'); void $panel.offsetWidth; $panel.classList.add('ag-in'); loadModels(); if (focus) $text.focus({ preventScroll: true }); scrollDown() }
    else { capturing = false; $settings.hidden = true; paintKey(); if (focus) $launch.focus({ preventScroll: true }) }
    persist();
  }
  function onKey(e) {
    if (e.isComposing || e.repeat) return;
    const k = { code: e.code, meta: e.metaKey, ctrl: e.ctrlKey, alt: e.altKey, shift: e.shiftKey };
    const eat = () => { e.preventDefault(); e.stopImmediatePropagation() };
    if (capturing) {
      if (e.key === 'Tab') { capturing = false; paintKey(); return }
      eat();
      if (e.key === 'Escape') { capturing = false; $hint.textContent = '已取消。'; paintKey(); return }
      if (/^(Meta|Control|Alt|Shift)(Left|Right)$/.test(k.code)) return;
      if (!KEY_RE.test(k.code) || !(k.meta || k.ctrl || k.alt) || (k.meta && k.ctrl)) { $hint.textContent = '请用 ⌘、Ctrl 或 ⌥ 加字母、数字或 F 键。'; return }
      if ((k.meta || k.ctrl) && !k.alt && !k.shift && /^Key[ACFHNOPQRSTVWXYZ]$/.test(k.code)) { $hint.textContent = '这个组合是常用命令，请换一个。'; return }
      setKey(k); $hint.textContent = '已保存。'; return;
    }
    if (hotkey && Object.keys(k).every(n => hotkey[n] === k[n])) { eat(); open($panel.hidden) }
    else if (!$panel.hidden && e.key === 'Escape' && $panel.contains(document.activeElement)) { eat(); busy ? stopWork() : open(false) }
  }
  const SEND_ICON = '<svg width="18" height="18" viewBox="0 0 24 24" fill="none" aria-hidden="true"><path d="M12 19V5M5.5 11.5 12 5l6.5 6.5" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/></svg>';
  function grow() { $text.style.height = 'auto'; $text.style.height = Math.min($text.scrollHeight, 160) + 'px'; $send.disabled = busy || !$text.value.trim() }

  function mount() {
    if ($panel) return;
    $launch = document.createElement('button'); $launch.type = 'button'; $launch.className = 'ag-launch'; $launch.id = 'ag-launch';
    $launch.setAttribute('aria-label', '科研 Agent'); $launch.setAttribute('aria-controls', 'ag-panel'); $launch.setAttribute('aria-expanded', 'false');
    $launch.innerHTML = '<svg width="22" height="22" viewBox="0 0 24 24" fill="none" aria-hidden="true"><path d="M12 2.5c.7 5.8 3.7 8.8 9.5 9.5-5.8.7-8.8 3.7-9.5 9.5-.7-5.8-3.7-8.8-9.5-9.5 5.8-.7 8.8-3.7 9.5-9.5Z" stroke="currentColor" stroke-width="1.6" stroke-linejoin="round"/></svg>';
    $panel = document.createElement('section'); $panel.className = 'ag'; $panel.id = 'ag-panel'; $panel.hidden = true;
    $panel.setAttribute('role', 'dialog'); $panel.setAttribute('aria-label', '科研 Agent');
    $panel.innerHTML = `<header class="ag-head"><div class="ag-title"><span class="ag-dot"></span><b>科研 Agent</b><span class="ag-ws">${workspace === 'library' ? '文献库' : '项目台'}</span></div>
<div class="ag-hbtn"><button type="button" class="ag-ic" data-ag="history" title="对话历史" aria-label="对话历史" aria-expanded="false"><svg width="17" height="17" viewBox="0 0 24 24" fill="none"><path d="M3.5 12a8.5 8.5 0 1 0 2.5-6" stroke="currentColor" stroke-width="1.7" stroke-linecap="round"/><path d="M3.5 4.5V8H7M12 7.5V12l3 2" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"/></svg></button><button type="button" class="ag-ic" data-ag="new" title="新对话" aria-label="新对话"><svg width="17" height="17" viewBox="0 0 24 24" fill="none"><path d="M12 5v14M5 12h14" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"/></svg></button>
<button type="button" class="ag-ic" data-ag="settings" title="设置" aria-label="设置" aria-expanded="false"><svg width="17" height="17" viewBox="0 0 24 24" fill="none"><circle cx="12" cy="12" r="3" stroke="currentColor" stroke-width="1.7"/><path d="M19.4 15a1.7 1.7 0 0 0 .3 1.8l.1.1a2 2 0 1 1-2.8 2.8l-.1-.1a1.7 1.7 0 0 0-1.8-.3 1.7 1.7 0 0 0-1 1.5V21a2 2 0 1 1-4 0v-.1a1.7 1.7 0 0 0-1.1-1.5 1.7 1.7 0 0 0-1.8.3l-.1.1a2 2 0 1 1-2.8-2.8l.1-.1a1.7 1.7 0 0 0 .3-1.8 1.7 1.7 0 0 0-1.5-1H3a2 2 0 1 1 0-4h.1a1.7 1.7 0 0 0 1.5-1.1 1.7 1.7 0 0 0-.3-1.8l-.1-.1a2 2 0 1 1 2.8-2.8l.1.1a1.7 1.7 0 0 0 1.8.3H9a1.7 1.7 0 0 0 1-1.5V3a2 2 0 1 1 4 0v.1a1.7 1.7 0 0 0 1 1.5 1.7 1.7 0 0 0 1.8-.3l.1-.1a2 2 0 1 1 2.8 2.8l-.1.1a1.7 1.7 0 0 0-.3 1.8V9a1.7 1.7 0 0 0 1.5 1H21a2 2 0 1 1 0 4h-.1a1.7 1.7 0 0 0-1.5 1Z" stroke="currentColor" stroke-width="1.4"/></svg></button>
<button type="button" class="ag-ic" data-ag="close" title="收起（Esc）" aria-label="收起"><svg width="17" height="17" viewBox="0 0 24 24" fill="none"><path d="M6 6l12 12M18 6 6 18" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"/></svg></button></div></header>
<div class="ag-modelbar"><select aria-label="对话模型"></select><button type="button" class="ag-link" data-ag="models">配置模型</button></div>
<section class="ag-settings" hidden><div class="ag-set-row"><span>打开 / 收起</span><button type="button" class="ag-ghost" data-ag="capture"></button><button type="button" class="ag-link" data-ag="reset">恢复默认</button><button type="button" class="ag-link" data-ag="nokey">不用快捷键</button></div>
<p class="ag-hint" role="status"></p><label class="ag-set-row"><input type="checkbox" data-ag="keep"> 保存对话历史（存在当前数据库及 SQLite 备份中，不进 JSON 导出）</label><div class="ag-set-row ag-consents"></div><p>快捷键只在文献库窗口里有效，项目台和文献页通用。</p></section>
<div class="ag-history" hidden></div><div class="ag-thread" role="log" aria-live="polite"></div>
<div class="ag-state" hidden><span class="ag-dots"><i></i><i></i><i></i></span><span class="ag-state-t"></span><button type="button" class="ag-link" data-ag="stop">停止</button></div>
<div class="ag-consent" hidden><div class="ag-consent-t"></div><label><input type="checkbox"> 也发送笔记、项目目标和核查记录的片段</label></div>
<form class="ag-form"><textarea rows="1" maxlength="4000" aria-label="给 Agent 的消息" placeholder="${workspace === 'library' ? '问点什么，或让我整理文献…' : '问点什么，或让我安排项目…'}"></textarea><button type="submit" class="ag-send" disabled aria-label="发送"></button></form>
<div class="ag-foot">Enter 发送 · Shift+Enter 换行 · Esc 收起</div>`;
    const q = s => $panel.querySelector(s);
    $thread = q('.ag-thread'); $text = q('textarea'); $send = q('.ag-send'); $model = q('select'); $state = q('.ag-state');
    $consent = q('.ag-consent'); $settings = q('.ag-settings'); $capture = q('[data-ag="capture"]'); $hint = q('.ag-hint');
    $send.innerHTML = SEND_ICON;
    $panel.addEventListener('click', e => {
      const b = e.target.closest('[data-ag]'); if (!b) return;
      const a = b.dataset.ag;
      if (a === 'close') open(false);
      else if (a === 'new') { if (busy) stopWork(); toggleHistory(false); showChat(newId(), []); $text.focus() }
      else if (a === 'history' || a === 'hclose') toggleHistory(a === 'history' ? !histOpen : false)
      else if (a === 'hopen') { const id = b.dataset.id; if (id === chatId) { toggleHistory(false); return } post('chat', { id }).then(c => { toggleHistory(false); showChat(c.id, c.messages) }).catch(e => addMessage('agent', e.message, 'error')) }
      else if (a === 'hdel') { post('forget', { id: b.dataset.id }).then(() => { if (b.dataset.id === chatId) showChat(newId(), []); toggleHistory(true) }) }
      else if (a === 'hall') { if (b.dataset.sure) { post('forget', { id: 'all-chats' }).then(() => { showChat(newId(), []); toggleHistory(true) }) } else { b.dataset.sure = '1'; b.textContent = '再点一次确认清空' } }
      else if (a === 'keep') { keepHistory = b.checked; save('localStorage', 'keep', keepHistory); if (keepHistory) saveChat() }
      else if (a === 'settings') { $settings.hidden = !$settings.hidden; b.setAttribute('aria-expanded', String(!$settings.hidden)); paintConsents(); place() }
      else if (a === 'models') { open(false, false); if (window.LitFeed && workspace === 'library') window.LitFeed.aiDialog(); else location.href = '/library#agent-model' }
      else if (a === 'suggest') send(b.textContent);
      else if (a === 'stop') stopWork();
      else if (a === 'capture') { capturing = true; $hint.textContent = '按 Esc 取消。'; paintKey() }
      else if (a === 'reset') setKey(DEFAULT_KEY);
      else if (a === 'nokey') setKey(null);
      else if (a === 'revoke') { delete consent[b.dataset.id]; save('localStorage', 'consent', consent); paintConsents(); paintConsent() }
    });
    function paintConsents() {
      const box = $panel.querySelector('.ag-consents'), ids = Object.keys(consent);
      box.innerHTML = ids.length ? '<span>已允许发送给</span>' + ids.map(id => { const p = models.find(x => x.id === id); return `<span class="ag-tag">${esc(p ? p.name : id)}${consent[id].details ? ' · 含笔记' : ''}<button type="button" class="ag-link" data-ag="revoke" data-id="${esc(id)}">撤销</button></span>` }).join('') : '';
    }
    $model.addEventListener('change', () => { [selected, selectedModel] = $model.value.split('\u0001'); save('localStorage', 'model', { provider: selected, model: selectedModel }); paintConsent(); persist() });
    q('form').addEventListener('submit', e => { e.preventDefault(); send($text.value) });
    $text.addEventListener('input', grow);
    $text.addEventListener('keydown', e => { if (e.key === 'Enter' && !e.shiftKey && !e.isComposing && e.keyCode !== 229) { e.preventDefault(); send($text.value) } });
    $launch.addEventListener('pointerdown', e => { if (e.button || !e.isPrimary) return; const r = $launch.getBoundingClientRect(); drag = { id: e.pointerId, sx: e.clientX, sy: e.clientY, x: r.left, y: r.top, moved: false }; try { $launch.setPointerCapture(e.pointerId) } catch (_) { } });
    $launch.addEventListener('pointermove', e => {
      if (!drag || e.pointerId !== drag.id) return; const dx = e.clientX - drag.sx, dy = e.clientY - drag.sy;
      if (!drag.moved && Math.hypot(dx, dy) < 6) return; drag.moved = true; $launch.classList.add('ag-drag');
      const a = usable(); pos = { x: clamp((drag.x + dx - 14) / a.x, 0, 1), y: clamp((drag.y + dy - 14) / a.y, 0, 1) }; place();
    });
    const end = e => { if (!drag || e.pointerId !== drag.id) return; if (drag.moved) { save('localStorage', 'position', pos); skipClick = true; setTimeout(() => skipClick = false, 350) } drag = null; $launch.classList.remove('ag-drag') };
    for (const n of ['pointerup', 'pointercancel', 'lostpointercapture']) $launch.addEventListener(n, end);
    $launch.addEventListener('click', () => { if (skipClick) { skipClick = false; return } open($panel.hidden) });
    addEventListener('keydown', onKey, true); addEventListener('resize', place);
    document.body.append($panel, $launch); paintKey(); place();
    q('[data-ag="keep"]').checked = keepHistory;
    if (typeof saved.chatId === 'string' && saved.chatId) chatId = saved.chatId;
    if (history.length) history.forEach(drawMessage); else { drawEmpty(); restoreChat() }
    if (saved.proposal && Array.isArray(saved.proposal.changes)) preview(saved.proposal);
    if (saved.open === true) open(true, false);
    if (typeof saved.job === 'string' && /^[0-9a-f]{12}$/.test(saved.job)) run(Promise.resolve({ job: saved.job }), saved.continuation === true, saved.jobProvider);
  }
  window.LitAgent = { open() { mount(); open(true) } };
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', mount, { once: true }); else mount();
})();
