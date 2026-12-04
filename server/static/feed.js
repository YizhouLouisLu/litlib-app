/* 今日 arXiv view and AI settings for the 文献库 page. Talks to /api/feed/* and /api/ai/* (server: litlib_feed.py, litlib_ai.py).
   The page exposes its helpers as window.LitLib before it first renders. */
(function () {
  'use strict';
  const L = () => window.LitLib;
  const esc = s => L().esc(s);
  const ic = (n, c) => L().ic(n, c);
  const TIERS = [['lib', '库内论文更新', '你文献库里的论文出了新版本'], ['must', '必看', '作者在你的关注名单里'],
    ['cite', '引用库内论文', '按引用库内论文的篇数从多到少，最多 20 篇'],
    ['rel', '相关', '关键词、相似度、项目或模型判断命中'], ['rest', '其余', '']];
  const KIND = { new: '新投稿', cross: '跨列', replace: '新版本', 'replace-cross': '新版本', cite: '引用你的库' };
  const STATES = [['open', '待处理'], ['later', '稍后读'], ['accepted', '已收入'], ['dismissed', '不相关']];
  let data = null, day = '', state = 'open', rev = -1, badgeN = 0, loading = null, showRest = false, focusId = '', aiSet = null;
  const openAb = new Set(), freshIds = new Set(), seenSent = new Set(), busy = {};

  const api = (p, o) => L().api(p, o);
  const fmtTime = t => { if (!t) return '从未'; const d = new Date(t * 1000); return d.toLocaleDateString('zh-CN', { month: 'numeric', day: 'numeric' }) + ' ' + d.toLocaleTimeString('zh-CN', { hour: '2-digit', minute: '2-digit' }) };
  const fmtDay = s => { if (!s) return ''; const d = new Date(s + 'T12:00:00'); return (d.getMonth() + 1) + ' 月 ' + d.getDate() + ' 日 ' + ['周日', '周一', '周二', '周三', '周四', '周五', '周六'][d.getDay()] };

  async function load() {
    if (loading) return loading;
    loading = (async () => {
      try {
        data = await api('/api/feed?day=' + encodeURIComponent(day) + '&state=' + state);
        if (state === 'open' && data.day && !day) day = data.day;
        rev = data.status.rev; badgeN = data.status.badge;
        for (const it of data.items) if (!it.seen && it.tier !== 'rest') freshIds.add(it.id);
      } catch (e) { data = data || { error: String(e.message || e) }; if (data) data.error = String(e.message || e) }
      finally { loading = null }
    })();
    return loading;
  }
  async function loadAi() { try { aiSet = await api('/api/ai/settings') } catch (e) { aiSet = null } return aiSet }

  /* ---------- page integration ---------- */
  function poll(r) {
    if (!r || r.feedRev === undefined) return;
    const b = r.feedBadge || 0, changed = r.feedRev !== rev;
    if (b !== badgeN) { badgeN = b; try { L().renderSide() } catch (e) { } }
    if (changed && L().view === 'arxiv' && !document.hidden && !document.querySelector('#ov:not([hidden])')) { load().then(draw) }
    else if (changed) rev = r.feedRev;
  }
  function render(main) {
    if (!data || data.error) { main.innerHTML = '<div class="wrap"><div class="fd-empty">正在读取…</div></div>'; load().then(() => { loadAi().then(draw) }); return }
    draw();
  }

  /* ---------- drawing ---------- */
  function draw() {
    const main = L().main; if (L().view !== 'arxiv' || !main) return;
    if (!data || data.error) { main.innerHTML = `<div class="wrap"><div class="fd-empty">读不到订阅：${esc(data && data.error)}</div></div>`; return }
    main.dataset.v = 'arxiv';
    const st = data.status;
    if (!st.enabled && !data.days.length) { main.innerHTML = intro(); return }
    const aiOn = aiSet && aiSet.enabled, rankP = aiOn && (aiSet.tasks.feed_rank || {}).provider;
    const dayOpts = data.days.map(d => `<option value="${esc(d.day)}"${d.day === data.day ? ' selected' : ''}>${esc(fmtDay(d.day))} · ${d.n} 篇${d.unseen ? ' · ' + d.unseen + ' 新' : ''}</option>`).join('');
    const tabs = STATES.map(([k, t]) => `<button class="${state === k ? 'on' : ''}" data-fa="tab" data-k="${k}">${t}${k !== 'open' && data.counts[k] ? ' ' + data.counts[k] : ''}</button>`).join('');
    const busyRank = busy['rank:' + data.day];
    let html = `<div class="wrap"><div class="fd-head"><div><h1 class="mh-title">今日 arXiv</h1>
<div class="fd-sub"><span>${st.running ? '正在更新' + (st.stage ? '（' + esc(st.stage) + '）' : '') + '…' : '更新于 ' + esc(fmtTime(st.lastFetch))}</span>${st.enabled ? '' : '<span class="bad">订阅已暂停</span>'}${st.error ? `<span class="bad">${esc(st.error)}</span>` : ''}</div></div>
<div class="fd-tools">${state === 'open' && data.days.length ? `<select class="in" data-fa="day" aria-label="选择日期">${dayOpts}</select>` : ''}
<button class="btn" data-fa="refresh"${st.running ? ' disabled' : ''}>${ic('refresh', 'sm')}${st.running ? '更新中…' : '刷新'}</button>
${state === 'open' && rankP ? `<button class="btn${busyRank ? ' busy' : ''}" data-fa="rank" title="用 ${esc(pname(rankP))} 给当天前 30 篇打分并写理由">${ic('ai', 'sm')}${busyRank ? '精排中…' : 'AI 精排'}</button>` : ''}
<button class="btn" data-fa="settings">${ic('gear', 'sm')}订阅设置</button><button class="btn" data-fa="ai">${ic('ai', 'sm')}AI 模型</button></div></div>
<div class="fd-tabs"><div class="segp" role="tablist">${tabs}</div></div>`;
    if (!data.items.length) html += `<div class="fd-empty">${state === 'open' ? (st.running ? '正在从 arXiv 取今天的列表…' : '这一天没有新论文。arXiv 周末不发布。') : '这里还没有论文。'}</div>`;
    else if (state === 'open') {
      for (const [t, name, hint] of TIERS) {
        const arr = data.items.filter(x => x.tier === t); if (!arr.length) continue;
        if (t === 'rest' && !showRest) { html += `<div class="fd-sec"><h2>${name}</h2><span class="n">${arr.length} 篇</span></div><button class="ghost fd-more" data-fa="rest">展开其余 ${arr.length} 篇</button>`; continue }
        html += `<div class="fd-sec"><h2>${name}</h2><span class="n">${arr.length} 篇</span>${hint ? `<span class="hint">${hint}</span>` : ''}</div><div class="fd-list">${arr.map(card).join('')}</div>`;
      }
    } else html += `<div class="fd-list">${data.items.map(card).join('')}</div>`;
    html += '</div>';
    main.innerHTML = html;
    L().typeset(main);
    if (focusId) { const el = main.querySelector(`[data-fid="${CSS.escape(focusId)}"]`); if (el) el.classList.add('kfocus') }
    if (state === 'open' && data.day && !seenSent.has(data.day) && data.days.some(d => d.day === data.day && d.unseen)) {
      seenSent.add(data.day);
      setTimeout(() => api('/api/feed/seen', { method: 'POST', body: { day: data.day } }).catch(() => { }), 1500);
    }
  }

  function pname(pid) { const p = aiSet && aiSet.providers.find(x => x.id === pid); return p ? p.name : (pid || '') }

  function card(it) {
    const fresh = freshIds.has(it.id), r = it.reasons || [], ai = it.ai || {}, ex = it.extra || {};
    const authors = (it.authors || '').split(/,\s*/).filter(Boolean);
    const hl = new Set((r.find(x => x.t === 'author') || {}).names || []);
    const au = authors.slice(0, 10).map(a => hl.has(a) ? `<b>${esc(a)}</b>` : esc(a)).join(', ') + (authors.length > 10 ? ` 等 ${authors.length} 人` : '');
    const chips = r.filter(x => x.t !== 'ai').map(x => {
      if ((x.t === 'lib' || x.t === 'inlib') && x.did) return `<a class="fr r-${x.t}" href="#paper-${encodeURIComponent(x.did)}">${esc(x.text)}</a>`;
      return `<span class="fr r-${x.t}" title="${esc(x.text)}">${esc(x.text)}</span>`
    }).join('');
    const aiLine = typeof ai.score === 'number' ? `<div class="fc-ai"><span class="sc" title="模型评分（0–10）">${ai.score}</span><span>${esc(ai.why || '')} <span class="by">· ${esc(pname(ai.by))}</span></span></div>` : '';
    const b = ai.brief;
    const brief = b ? `<dl class="fc-brief"><dt>一句话</dt><dd>${esc(b.tldr)}</dd><dt>结果</dt><dd>${esc(b.result)}</dd><dt>方法</dt><dd>${esc(b.method)}</dd><dt>与你的关系</dt><dd>${esc(b.relevance)}</dd><dt class="by">由 ${esc(pname(b.by))} 生成，仅供初筛</dt></dl>` : '';
    const ab = openAb.has(it.id) ? `<div class="fc-ab">${esc(it.abstract)}</div>` : '';
    const aiOn = aiSet && aiSet.enabled, briefP = aiOn && (aiSet.tasks.paper_brief || {}).provider, bb = busy['brief:' + it.id];
    const url = 'https://arxiv.org/abs/' + encodeURI(it.id);
    let acts;
    if (it.state === 'accepted') acts = `${ex.did ? `<a class="btn" href="#paper-${encodeURIComponent(ex.did)}">打开文献</a>` : ''}`;
    else if (it.state === 'dismissed' || it.state === 'later') acts = `<button class="pill-dark" data-fa="accept">收入文献库</button><button class="btn" data-fa="restore">移回待处理</button>`;
    else acts = `<button class="pill-dark" data-fa="accept" title="收入文献库（A）">收入文献库</button><button class="btn" data-fa="later" title="稍后读（L）">稍后读</button><button class="ghost" data-fa="dismiss" title="不相关（X）：以后类似的论文会排得靠后">不相关</button>`;
    return `<article class="fc t-${esc(it.tier)}" data-fid="${esc(it.id)}" tabindex="0">
<div class="fc-top"><span class="fc-kind k-${esc(it.kind)}">${esc(KIND[it.kind] || it.kind)}</span><span class="mono">${esc(it.id)}${it.ver > 1 ? 'v' + it.ver : ''}</span><span>${esc((it.cats || []).slice(0, 4).join(' · '))}</span>${fresh && !it.state ? '<span class="fc-new">新</span>' : ''}${state !== 'open' ? `<span>${esc(fmtDay(it.day))}</span>` : ''}</div>
<h3 class="fc-title"><a href="${url}" target="_blank" rel="noopener">${esc(it.title)}</a></h3>
<div class="fc-au">${au}</div>${chips ? `<div class="fc-why">${chips}</div>` : ''}${aiLine}${brief}${ab}
<div class="fc-acts">${acts}<button class="ghost" data-fa="abs" title="摘要（E）">${openAb.has(it.id) ? '收起摘要' : '摘要'}</button><span class="fc-sp"></span>
${briefP ? `<button class="ghost${bb ? ' busy' : ''}" data-fa="brief">${ic('ai', 'sm')}${bb ? '生成中…' : (b ? '重新速读' : 'AI 速读')}</button>` : ''}
<button class="ghost" data-fa="prompt" title="复制一段提示词，粘贴给任意模型">复制提示词</button>
<a class="ghost" href="https://arxiv.org/pdf/${encodeURI(it.id)}" target="_blank" rel="noopener">PDF</a></div></article>`;
  }

  function intro() {
    return `<div class="wrap fd-intro"><h1 class="mh-title">今日 arXiv</h1>
<p class="sub">每天从 arXiv 取你关注分类的新论文，按和你文献库、项目的关系排序。每篇都写明推荐理由，一键收进文献库。</p>
<ul><li><b>必看</b>：作者在你的关注名单里。</li>
<li><b>引用库内论文</b>：根据 INSPIRE 已识别的引用，按引用了库内多少篇论文从多到少列出，最多 20 篇。</li>
<li><b>相关</b>：命中关键词、和库里论文相似，或可能和某个项目有关。全部在本机计算。</li>
<li><b>库内论文更新</b>：你库里的论文在 arXiv 上出了新版本。</li>
<li>可选：接上本机的 Codex、Gemini、Antigravity CLI 或其他模型 API，做精排和单篇速读。默认关闭，在“AI 模型”里打开。</li></ul>
<p class="sub">只访问 arXiv（RSS，最多每 3 小时一次）和 INSPIRE；不会上传你的文献库、笔记或 PDF。</p>
<div class="fd-cats"><input class="in" id="fdCats" value="gr-qc hep-th astro-ph.CO" aria-label="arXiv 分类"><button class="pill-dark" data-fa="subscribe">开始订阅</button><button class="ghost" data-fa="ai">${ic('ai', 'sm')}AI 模型…</button></div>
<p class="sub">分类用空格分开，例如 gr-qc hep-th astro-ph.CO math-ph。之后可以在“订阅设置”里加关键词和关注作者。</p></div>`;
  }

  /* ---------- actions ---------- */
  async function act(a, el) {
    const fc = el.closest('.fc'), id = fc && fc.dataset.fid, it = id && data.items.find(x => x.id === id);
    if (fc) setFocus(id, false);
    switch (a) {
      case 'tab': state = el.dataset.k; await load(); draw(); break;
      case 'day': day = el.value; showRest = false; await load(); draw(); break;
      case 'rest': showRest = true; draw(); break;
      case 'refresh': try { await api('/api/feed/refresh', { method: 'POST', body: {} }); L().status('正在更新…'); await load(); draw(); watchRun() } catch (e) { L().status(e.message, true) } break;
      case 'subscribe': {
        const cats = (document.getElementById('fdCats') || {}).value || '';
        try { await api('/api/feed/settings', { method: 'POST', body: { enabled: true, cats } }); L().status('已订阅，正在取今天的列表…'); await load(); draw(); watchRun() } catch (e) { L().status(e.message, true) } break
      }
      case 'settings': settingsDlg(); break;
      case 'ai': aiDlg(); break;
      case 'abs': openAb.has(id) ? openAb.delete(id) : openAb.add(id); redrawCard(id); break;
      case 'later': case 'dismiss': case 'restore':
        try { await api('/api/feed/state', { method: 'POST', body: { id, state: a === 'restore' ? '' : a === 'later' ? 'later' : 'dismissed' } }); data.items = data.items.filter(x => x.id !== id); if (a !== 'restore') nextFocus(id); draw(); L().status(a === 'later' ? '已放进稍后读' : a === 'dismiss' ? '已标为不相关' : '已移回待处理') } catch (e) { L().status(e.message, true) } break;
      case 'accept': acceptDlg(it); break;
      case 'prompt': L().copy(promptFor(it), '提示词'); break;
      case 'brief': runJob('brief:' + id, '/api/feed/ai-brief', { id }, '速读卡'); break;
      case 'rank': runJob('rank:' + data.day, '/api/feed/ai-rank', { day: data.day }, 'AI 精排'); break;
    }
  }
  function redrawCard(id) {
    const el = L().main.querySelector(`[data-fid="${CSS.escape(id)}"]`), it = data.items.find(x => x.id === id);
    if (!el || !it) return; const tmp = document.createElement('div'); tmp.innerHTML = card(it); const n = tmp.firstElementChild;
    el.replaceWith(n); if (id === focusId) n.classList.add('kfocus'); if (/\$|\\\(/.test(n.textContent)) L().typeset(n);
  }
  function watchRun() {
    let n = 0; const t = setInterval(async () => {
      n++; try { const s = (await api('/api/feed/settings')).status; if (!s.running || n > 120) { clearInterval(t); day = ''; await load(); draw(); if (s.error) L().status(s.error, true) } else if (data) { data.status = s; if (L().view === 'arxiv') draw() } } catch (e) { clearInterval(t) }
    }, 2500);
  }
  async function runJob(key, path, body, what) {
    if (busy[key]) return;
    let jid;
    try { jid = (await api(path, { method: 'POST', body })).job } catch (e) { L().status(e.message, true); return }
    busy[key] = jid; draw();
    const t0 = Date.now();
    for (; ;) {
      await new Promise(r => setTimeout(r, 1500));
      let j; try { j = await api('/api/ai/jobs/' + jid) } catch (e) { j = { status: 'error', error: e.message } }
      if (['done', 'error', 'cancelled'].includes(j.status) || Date.now() - t0 > 15 * 60 * 1000) {
        delete busy[key];
        if (j.status === 'done') L().status(what + '完成' + (j.cached ? '（用了缓存）' : ''));
        else if (j.status === 'error') L().status(what + '失败：' + (j.error || ''), true);
        await load(); draw(); return;
      }
    }
  }
  function promptFor(it) {
    return `请帮我判断这篇 arXiv 论文值不值得细读，并用中文给出：一句话结论、主要结果、方法与关键假设、和我的研究可能的关系。\n\n我的研究：引力、广义相对论、宇宙学。${(feedSet && feedSet.interests) || ''}\n\n标题：${it.title}\n作者：${it.authors}\narXiv：${it.id}\n摘要：${it.abstract}`;
  }

  /* ---------- keyboard ---------- */
  function cards() { return [...L().main.querySelectorAll('.fc')] }
  function setFocus(id, scroll = true) {
    focusId = id; for (const c of cards()) c.classList.toggle('kfocus', c.dataset.fid === id);
    const el = cards().find(c => c.dataset.fid === id); if (el && scroll) { el.focus({ preventScroll: true }); el.scrollIntoView({ block: 'nearest', behavior: matchMedia('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth' }) }
  }
  function nextFocus(id) { const cs = cards(), i = cs.findIndex(c => c.dataset.fid === id); const n = cs[i + 1] || cs[i - 1]; focusId = n ? n.dataset.fid : '' }
  document.addEventListener('keydown', e => {
    if (!window.LitLib || L().view !== 'arxiv' || e.metaKey || e.ctrlKey || e.altKey) return;
    if (/^(INPUT|TEXTAREA|SELECT)$/.test(e.target.tagName) || !document.getElementById('ov').hidden) return;
    const cs = cards(); if (!cs.length) return;
    let i = cs.findIndex(c => c.dataset.fid === focusId);
    const k = e.key.toLowerCase();
    if (k === 'j' || k === 'arrowdown' && e.target.closest('.fc')) { e.preventDefault(); setFocus(cs[Math.min(cs.length - 1, i + 1)].dataset.fid); return }
    if (k === 'k' || k === 'arrowup' && e.target.closest('.fc')) { e.preventDefault(); setFocus(cs[Math.max(0, i - 1)].dataset.fid); return }
    if (i < 0) return;
    const el = cs[i], btn = s => el.querySelector(`[data-fa="${s}"]`);
    const map = { a: 'accept', x: 'dismiss', l: 'later', e: 'abs' };
    if (map[k] && btn(map[k])) { e.preventDefault(); act(map[k], btn(map[k])) }
    else if (k === 'enter' && e.target === el) { e.preventDefault(); act('abs', btn('abs')) }
    else if (k === 'o') { e.preventDefault(); const a = el.querySelector('.fc-title a'); a && a.click() }
  });
  document.addEventListener('click', e => {
    if (!window.LitLib || L().view !== 'arxiv') return;
    const a = e.target.closest('[data-fa]'); if (!a || !L().main.contains(a) || a.tagName === 'SELECT') return;
    e.preventDefault(); e.stopPropagation(); act(a.dataset.fa, a);
  }, true);
  document.addEventListener('change', e => { const a = e.target.closest('select[data-fa]'); if (a && L().main.contains(a)) act(a.dataset.fa, a) }, true);

  /* ---------- take a paper into the library ---------- */
  function acceptDlg(it) {
    if (!it) return;
    const ex = it.extra || {};
    const projs = L().projects, sug = (ex.projects || [])[0] || ((it.ai || {}).projects || [])[0] || '';
    L().overlay(`<div class="fd-dlg"><h3>收入文献库</h3><p class="sub">${esc(it.title)}</p>
<div class="fd-f"><label>标签</label><div class="fd-chips" id="acTags">${(ex.tags || []).map(t => `<button class="on" data-t="${esc(t)}">${esc(L().tagLabel(t))}</button>`).join('') || '<small>没有建议的标签</small>'}</div>
<input id="acTagIn" list="dl-tags" placeholder="再加一个标签，回车确认（例如 领域/宇宙学）"><small>建议的标签来自和它最像的库内论文。</small></div>
<div class="fd-f"><label for="acProj">项目</label><select id="acProj"><option value="">不归入项目（进收件箱）</option>${projs.map(p => `<option value="${esc(p.id)}"${p.id === sug ? ' selected' : ''}>${esc(p.name)}</option>`).join('')}</select>${sug ? '<small>预选的是本机判断最相关的项目。</small>' : ''}</div>
<p class="sub">会先向 INSPIRE 查这篇；INSPIRE 还没收录的新论文先用 arXiv 信息建条目，之后自动补全。不会下载 PDF。</p>
<div class="row end"><button class="btn" data-x="close">取消</button><button class="pill-dark" id="acGo">收入</button></div></div>`);
    const box = document.getElementById('acTags');
    box.addEventListener('click', e => { const b = e.target.closest('button[data-t]'); if (b) { b.classList.toggle('on') } });
    const inp = document.getElementById('acTagIn');
    inp.addEventListener('keydown', e => {
      if (e.key !== 'Enter') return; e.preventDefault(); const v = inp.value.trim(); if (!v) return;
      if (!box.querySelector(`[data-t="${CSS.escape(v)}"]`)) { if (box.querySelector('small')) box.innerHTML = ''; box.insertAdjacentHTML('beforeend', `<button class="on" data-t="${esc(v)}">${esc(L().tagLabel(v))}</button>`) } inp.value = '';
    });
    document.getElementById('acGo').onclick = async ev => {
      const b = ev.currentTarget; b.disabled = true; b.textContent = '查询 INSPIRE…';
      const pick = [...box.querySelectorAll('button.on')].map(x => x.dataset.t), extra = inp.value.trim(); if (extra) pick.push(extra);
      try {
        const r = await api('/api/feed/accept', { method: 'POST', body: { id: it.id, project: document.getElementById('acProj').value, tags: pick } });
        L().closeOv(); L().status(r.status === 'provisional' ? '已收入（INSPIRE 还没收录，之后自动补全）' : (r.status === 'updated' ? '已在库里，已更新：' : '已收入：') + (r.key || ''));
        nextFocus(it.id); data.items = data.items.filter(x => x.id !== it.id); draw(); L().pull(true);
      } catch (e) { b.disabled = false; b.textContent = '收入'; L().status(e.message, true) }
    };
  }

  /* ---------- subscription settings ---------- */
  let feedSet = null;
  async function settingsDlg() {
    let s, sug = [];
    try { s = (await api('/api/feed/settings')).settings; feedSet = s } catch (e) { L().status(e.message, true); return }
    L().overlay(`<div class="fd-dlg"><h3>订阅设置</h3><div class="fd-scroll">
<label class="fd-ck"><input type="checkbox" id="fsOn"${s.enabled ? ' checked' : ''}> 订阅每日 arXiv</label>
<div class="fd-f"><label for="fsCats">分类</label><input id="fsCats" value="${esc(s.cats.join(' '))}"><small>用空格分开，例如 gr-qc hep-th astro-ph.CO math-ph。</small></div>
<div class="fd-f"><label>包括</label><div class="fd-row" style="flex:none"><label class="fd-ck"><input type="checkbox" id="fsNew"${s.kinds.new ? ' checked' : ''}> 新投稿</label><label class="fd-ck"><input type="checkbox" id="fsCross"${s.kinds.cross ? ' checked' : ''}> 跨列</label><label class="fd-ck"><input type="checkbox" id="fsRep"${s.kinds.replace ? ' checked' : ''}> 所有新版本</label></div><small>库内论文的新版本总会显示。</small></div>
<div class="fd-f"><label for="fsInt">研究兴趣</label><textarea id="fsInt" placeholder="例如：标量诱导引力波的规范问题；渐近对称性与协变相空间；拟局域荷。">${esc(s.interests)}</textarea><small>一两句话。只在你打开 AI 精排或速读时发给所选模型；本机排序不用它。</small></div>
<div class="fd-f"><label for="fsKw">关键词</label><textarea id="fsKw" placeholder="每行一个。用 | 写同义词，末尾加 * 匹配词头&#10;SIGW | scalar-induced gravitational wave&#10;covariant phase space&#10;quasilocal | quasi-local&#10;holograph*">${esc(s.keywords.join('\n'))}</textarea><small>大小写、单复数、连字符不影响匹配。</small></div>
<div class="fd-f"><label for="fsAu">关注作者</label><textarea id="fsAu" placeholder="每行一位，例如 R. M. Wald 或 Wald, Robert">${esc(s.authors.join('\n'))}</textarea><div class="fd-chips" id="fsSug"><small>正在找你库里常见的作者…</small></div></div>
<label class="fd-ck"><input type="checkbox" id="fsCite"${s.citations ? ' checked' : ''}> 查 INSPIRE：按引用库内论文的篇数推荐，每天最多 20 篇</label>
<div class="fd-f" style="max-width:260px"><label for="fsKeep">保留天数</label><input id="fsKeep" type="number" min="7" max="365" value="${s.keepDays}"><small>“稍后读”和“已收入”另外保留。</small></div>
</div><div class="row end"><button class="btn" data-x="close">取消</button><button class="pill-dark" id="fsSave">保存</button></div></div>`);
    api('/api/feed/authors').then(r => {
      sug = r.authors || []; const box = document.getElementById('fsSug'); if (!box) return;
      box.innerHTML = sug.length ? '<small style="width:100%">库里常见的作者（点一下加入）：</small>' + sug.map(a => `<button data-a="${esc(a.name)}">${esc(a.name)} · ${a.n}</button>`).join('') : '<small>库里没有重复出现的作者。</small>';
      box.onclick = e => { const b = e.target.closest('button[data-a]'); if (!b) return; const ta = document.getElementById('fsAu'); const lines = ta.value.split('\n').map(x => x.trim()).filter(Boolean); if (!lines.includes(b.dataset.a)) lines.push(b.dataset.a); ta.value = lines.join('\n'); b.classList.add('on') };
    }).catch(() => { });
    document.getElementById('fsSave').onclick = async () => {
      const v = id => document.getElementById(id);
      const body = { enabled: v('fsOn').checked, cats: v('fsCats').value, kinds: { new: v('fsNew').checked, cross: v('fsCross').checked, replace: v('fsRep').checked },
        interests: v('fsInt').value, keywords: v('fsKw').value, authors: v('fsAu').value, citations: v('fsCite').checked, keepDays: +v('fsKeep').value || 60 };
      try { const r = await api('/api/feed/settings', { method: 'POST', body }); feedSet = r.settings; L().closeOv(); L().status('已保存，正在重新排序'); setTimeout(async () => { await load(); draw() }, 1200); if (r.status.running) watchRun() }
      catch (e) { L().status(e.message, true) }
    };
  }

  /* ---------- AI models ---------- */
  const PRESETS = [['OpenAI', 'https://api.openai.com/v1'], ['DeepSeek', 'https://api.deepseek.com/v1'], ['Kimi（Moonshot）', 'https://api.moonshot.cn/v1'],
    ['通义（DashScope）', 'https://dashscope.aliyuncs.com/compatible-mode/v1'], ['OpenRouter', 'https://openrouter.ai/api/v1'],
    ['Ollama（本机）', 'http://127.0.0.1:11434/v1'], ['LM Studio（本机）', 'http://127.0.0.1:1234/v1']];
  const TYPE = { codex: 'Codex CLI · 用你登录的 Codex 账号', gemini: 'Gemini CLI · 用你登录的 Google 账号', agy: 'Antigravity CLI（agy）· 用你登录的 Antigravity 账号', openai: 'OpenAI 兼容 API' };
  let det = null, draft = null;
  async function aiDlg() {
    await loadAi(); if (!aiSet) { L().status('读不到 AI 设置', true); return }
    draft = JSON.parse(JSON.stringify({ enabled: aiSet.enabled, providers: aiSet.providers, tasks: aiSet.tasks, dailyLimit: aiSet.dailyLimit, sendGoals: aiSet.sendGoals }));
    drawAi();
    if (!det) { api('/api/ai/detect').then(d => { det = d; drawDet() }).catch(() => { }) } else drawDet();
  }
  function modelField(p, i) {
    const presets = ((aiSet || {}).modelPresets || {})[p.type];
    const plain = `<input data-k="model" data-i="${i}" value="${esc(p.model || '')}" placeholder="${p.type === 'openai' ? '模型名（必填）' : '模型（留空用 CLI 默认）'}" aria-label="模型">`;
    if (!presets) return plain;
    const known = !p._custom && presets.some(m => m.id === (p.model || ''));
    return `<select data-model="${i}" aria-label="模型">${presets.map(m => `<option value="${esc(m.id)}"${known && (p.model || '') === m.id ? ' selected' : ''}>${esc(m.label)}</option>`).join('')}<option value="__custom"${known ? '' : ' selected'}>其他（手动填写模型名）</option></select>${known ? '' : plain}`;
  }
  function drawAi() {
    const s = aiSet, d = draft, logOpen = document.getElementById('aiLog') && document.getElementById('aiLog').open;
    const pv = (p, i) => {
      const keyNote = p.hasKey ? `已保存在${esc(s.keyStore)}` : '还没有保存 key';
      return `<div class="ai-pv" data-i="${i}"><div class="ai-pv-h"><b>${esc(p.name)}</b><span class="ty">${esc(TYPE[p.type])}</span><span class="sp"></span><span class="ai-msg" id="pvMsg${i}"></span><button class="btn" data-ai="test" data-i="${i}">测试</button><button class="ghost" data-ai="rm" data-i="${i}" aria-label="删除">删除</button></div>
<div class="fd-row"><input data-k="name" data-i="${i}" value="${esc(p.name)}" placeholder="名称" aria-label="名称">${modelField(p, i)}</div>
${p.type === 'openai' ? `<div class="fd-row"><input data-k="baseUrl" data-i="${i}" value="${esc(p.baseUrl || '')}" placeholder="https://…/v1" aria-label="API 地址"></div>
<div class="fd-row"><input type="password" id="key${i}" placeholder="${esc(keyNote)}" autocomplete="off" aria-label="API key"><button class="btn" style="flex:none" data-ai="key" data-i="${i}">保存 key</button>${p.hasKey ? `<button class="ghost" style="flex:none" data-ai="unkey" data-i="${i}">删除 key</button>` : ''}</div>`
          : `<div class="fd-row"><input data-k="path" data-i="${i}" value="${esc(p.path || '')}" placeholder="可执行文件路径（留空自动查找）" aria-label="可执行文件路径"${s.secretMode ? '' : ' disabled title="只能在文献库应用里设置"'}></div>
${p.type === 'codex' ? `<label class="fd-ck"><input type="checkbox" data-k="useUserConfig" data-i="${i}"${p.useUserConfig ? ' checked' : ''}> 使用我的 Codex 配置（config.toml，包括其中的 MCP 服务器）</label>` : ''}`}</div>`
    };
    const prov = d.providers.map(pv).join('') || '<p class="sub">还没有添加模型。</p>';
    const tasks = s.tasksInfo.filter(t => t.name !== 'ping' && t.name !== 'library_agent').map(t => {
      const cur = d.tasks[t.name] || {};
      return `<div class="ai-task"><div class="fd-row"><b style="flex:none">${esc(t.title)}</b><select data-task="${t.name}" aria-label="${esc(t.title)} 用的模型"><option value="">不用</option>${d.providers.map(p => `<option value="${esc(p.id)}"${cur.provider === p.id ? ' selected' : ''}>${esc(p.name)}</option>`).join('')}</select>
${t.auto ? `<label class="fd-ck" style="flex:none"><input type="checkbox" data-auto="${t.name}"${cur.auto ? ' checked' : ''}> 每天更新后自动运行</label>` : ''}</div><div class="sends">发送：${esc(t.sends)}</div></div>`
    }).join('');
    L().overlay(`<div class="fd-dlg"><h3>AI 模型</h3><div class="fd-scroll">
<label class="fd-ck"><input type="checkbox" id="aiOn"${d.enabled ? ' checked' : ''}> 启用 AI 功能（关闭时不会调用任何模型）</label>
<div class="ai-warn">arXiv 精排和速读卡不会替你收录或打标签。科研 Agent 的模型与权限在浮动对话框中选择。CLI 在临时工作目录运行，使用各自的沙箱或默认审批设置。临时目录不是文件访问隔离。API key 存在${esc(s.keyStore)}，不进数据库，也不进备份。${s.secretMode ? '' : '<br>当前不是在文献库应用里打开，不能设置可执行文件路径。'}</div>
<div class="fd-f"><label>本机检测</label><div class="ai-det" id="aiDet">正在检测…</div></div>
<div class="fd-f"><label>模型</label>${prov}<div class="fd-row" style="flex:none"><select id="aiPreset" aria-label="添加 API"><option value="">添加 OpenAI 兼容 API…</option>${PRESETS.map(([n, u], i) => `<option value="${i}">${esc(n)}</option>`).join('')}<option value="custom">自定义地址</option></select></div></div>
<div class="fd-f"><label>任务</label>${tasks}</div>
<label class="fd-ck"><input type="checkbox" id="aiGoals"${d.sendGoals ? ' checked' : ''}> 同时发送项目目标（默认只发项目名称）</label>
<div class="fd-row"><div class="fd-f" style="margin:6px 0"><label for="aiLim">每天最多调用</label><input id="aiLim" type="number" min="0" max="1000" value="${d.dailyLimit}"><small>今天已用 ${s.usedToday} 次；命中缓存不算。0 表示不限。</small></div></div>
<details id="aiLog"${logOpen ? ' open' : ''}><summary>调用记录</summary><div id="aiLogBody" class="sub">读取中…</div></details>
</div><div class="row end"><button class="btn" data-x="close">取消</button><button class="pill-dark" id="aiSave">保存</button></div></div>`);
    const ov = document.getElementById('ov');
    ov.querySelectorAll('select[data-model]').forEach(el => el.addEventListener('change', () => {
      const p = d.providers[+el.dataset.model];
      if (el.value === '__custom') { p._custom = true; drawAi(); drawDet(); const inp = ov.querySelector(`input[data-k="model"][data-i="${el.dataset.model}"]`); inp && inp.focus() }
      else { p._custom = false; p.model = el.value }
    }));
    ov.querySelectorAll('[data-k]').forEach(el => el.addEventListener(el.type === 'checkbox' ? 'change' : 'input', () => { const p = d.providers[+el.dataset.i]; p[el.dataset.k] = el.type === 'checkbox' ? el.checked : el.value }));
    ov.querySelectorAll('[data-task]').forEach(el => el.addEventListener('change', () => { d.tasks[el.dataset.task] = Object.assign(d.tasks[el.dataset.task] || {}, { provider: el.value }) }));
    ov.querySelectorAll('[data-auto]').forEach(el => el.addEventListener('change', () => { d.tasks[el.dataset.auto] = Object.assign(d.tasks[el.dataset.auto] || {}, { auto: el.checked }) }));
    document.getElementById('aiOn').onchange = e => d.enabled = e.target.checked;
    document.getElementById('aiGoals').onchange = e => d.sendGoals = e.target.checked;
    document.getElementById('aiLim').oninput = e => d.dailyLimit = +e.target.value || 0;
    document.getElementById('aiPreset').onchange = e => {
      const v = e.target.value; if (!v) return; const pr = v === 'custom' ? ['API', 'https://'] : PRESETS[+v];
      d.providers.push({ id: 'api-' + Math.random().toString(36).slice(2, 7), type: 'openai', name: pr[0], baseUrl: pr[1], model: '' }); drawAi(); drawDet();
    };
    ov.querySelectorAll('[data-ai]').forEach(b => b.addEventListener('click', () => aiAct(b.dataset.ai, +b.dataset.i, b)));
    document.getElementById('aiLog').addEventListener('toggle', e => { if (e.target.open) drawLog() });
    if (logOpen) drawLog();
    document.getElementById('aiSave').onclick = async () => { if (await saveAi()) { L().closeOv(); L().status('AI 设置已保存'); if (L().view === 'arxiv') draw() } };
  }
  function drawDet() {
    const box = document.getElementById('aiDet'); if (!box || !det) return;
    const has = t => draft.providers.some(p => p.type === t);
    const row = (t, nm) => det[t] && det[t].path ? `<span class="tag c-green">${nm} ${esc(det[t].version || '')}</span>${has(t) ? '' : `<button class="btn" data-add="${t}">添加</button>`}` : `<span class="tag c-gray">没找到 ${nm}</span>`;
    box.innerHTML = row('codex', 'Codex CLI') + row('gemini', 'Gemini CLI') + row('agy', 'Antigravity CLI') + (det.ollama && det.ollama.running ? `<span class="tag c-green">Ollama · ${det.ollama.models.length} 个模型</span>${draft.providers.some(p => (p.baseUrl || '').includes(':11434')) ? '' : '<button class="btn" data-add="ollama">添加</button>'}` : '') + '<button class="ghost" data-add="redetect">重新检测</button>' + (['codex', 'gemini', 'agy'].some(k => !(det[k] || {}).path) && (det.probe || []).length ? `<small style="width:100%;color:var(--mut)">检测过程：${esc(det.probe.join('；'))}。如果装在别处，可在下面添加后填可执行文件路径（终端里运行 <span class="mono">which codex</span>、<span class="mono">which agy</span> 查看）。</small>` : '');
    box.onclick = async e => {
      const b = e.target.closest('[data-add]'); if (!b) return; const t = b.dataset.add;
      if (t === 'redetect') { box.textContent = '正在检测…'; det = await api('/api/ai/detect?refresh=1').catch(() => null); drawDet(); return }
      if (t === 'ollama') draft.providers.push({ id: 'ollama', type: 'openai', name: 'Ollama', baseUrl: 'http://127.0.0.1:11434/v1', model: det.ollama.models[0] || '' });
      else draft.providers.push({ id: t, type: t, name: { codex: 'Codex CLI', gemini: 'Gemini CLI', agy: 'Antigravity CLI' }[t], model: '', path: '' });
      for (const k of ['feed_rank', 'paper_brief']) if (!(draft.tasks[k] || {}).provider) draft.tasks[k] = Object.assign(draft.tasks[k] || {}, { provider: draft.providers[draft.providers.length - 1].id });
      drawAi(); drawDet();
    };
  }
  async function drawLog() {
    const box = document.getElementById('aiLogBody'); if (!box) return;
    try {
      const r = await api('/api/ai/log'); const st = { ok: '成功', error: '失败', cancelled: '取消' };
      box.innerHTML = r.log.length ? `<table class="ai-log"><tr><th>时间</th><th>任务</th><th>模型</th><th>发送</th><th>耗时</th><th>结果</th></tr>${r.log.slice(0, 40).map(x => `<tr><td>${esc(fmtTime(x.ts))}</td><td>${esc(x.task)}</td><td>${esc(pname(x.provider))}</td><td>${x.cached ? '缓存' : (x.bytes / 1024).toFixed(1) + ' KB'}</td><td>${x.ms ? (x.ms / 1000).toFixed(1) + ' s' : ''}</td><td title="${esc(x.note || '')}">${st[x.status] || esc(x.status)}${x.note ? ' · ' + esc(x.note.slice(0, 60)) : ''}</td></tr>`).join('')}</table>` : '还没有调用。';
    } catch (e) { box.textContent = e.message }
  }
  async function saveAi() {
    try { aiSet = await api('/api/ai/settings', { method: 'POST', body: draft }); draft.providers = JSON.parse(JSON.stringify(aiSet.providers)); return true }
    catch (e) { L().status(e.message, true); return false }
  }
  async function aiAct(a, i, b) {
    const p = draft.providers[i], msg = document.getElementById('pvMsg' + i);
    const say = (t, c) => { if (msg) { msg.textContent = t; msg.className = 'ai-msg ' + (c || '') } };
    if (a === 'rm') { draft.providers.splice(i, 1); for (const k in draft.tasks) if (draft.tasks[k].provider === p.id) draft.tasks[k].provider = ''; drawAi(); drawDet(); return }
    if (!(await saveAi())) return;
    if (a === 'key' || a === 'unkey') {
      const v = a === 'key' ? (document.getElementById('key' + i) || {}).value || '' : '';
      if (a === 'key' && !v.trim()) { say('先填 key', 'bad'); return }
      try { aiSet = await api('/api/ai/key', { method: 'POST', body: { provider: p.id, key: v } }); draft.providers = JSON.parse(JSON.stringify(aiSet.providers)); drawAi(); drawDet(); L().status(a === 'key' ? 'key 已保存' : 'key 已删除') } catch (e) { say(e.message, 'bad') }
      return;
    }
    if (a === 'test') {
      say('测试中…'); b.disabled = true;
      try {
        const jid = (await api('/api/ai/test', { method: 'POST', body: { provider: p.id } })).job;
        for (; ;) {
          await new Promise(r => setTimeout(r, 1200)); const j = await api('/api/ai/jobs/' + jid);
          if (j.status === 'done') { say('可以用 · ' + ((j.result || {}).note || '') + ' · ' + ((j.finished - j.started) || 0).toFixed(1) + ' s', 'ok'); break }
          if (j.status === 'error' || j.status === 'cancelled') { say(j.error || '失败', 'bad'); break }
        }
      } catch (e) { say(e.message, 'bad') }
      b.disabled = false;
    }
  }

  window.LitFeed = { render, poll, badge: () => badgeN, aiDialog: aiDlg, settingsDialog: settingsDlg };
})();
