/* Command palette (⌘K / Ctrl K) for pages that do not have their own.
   LitCmdk.init(groupsFn, placeholder): groupsFn(query, tokens) returns [[groupLabel, [{i, t, s, run}]], …].
   LitCmdk.open() / LitCmdk.close(). Matching is up to the page; hit(tokens, ...fields) is provided as a helper. */
(function () {
  const css = `
#lck{position:fixed;inset:0;z-index:90;background:rgba(10,11,14,.38);backdrop-filter:blur(6px);-webkit-backdrop-filter:blur(6px);display:flex;justify-content:center;align-items:flex-start;padding:12vh 12px 0}
#lck[hidden]{display:none}
#lck .lck-box{width:min(640px,100%);background:var(--bg,#fff);color:var(--fg,#111);border-radius:22px;box-shadow:0 30px 80px rgba(0,0,0,.28);overflow:hidden;display:flex;flex-direction:column;max-height:70vh}
#lck .lck-in{display:flex;align-items:center;gap:10px;padding:14px 18px;border-bottom:1px solid var(--line,rgba(0,0,0,.1))}
#lck .lck-in input{flex:1;border:0;outline:0;background:transparent;font:inherit;font-size:16px;color:inherit}
#lck .lck-in kbd{font-size:11px;opacity:.6}
#lck .lck-list{overflow:auto;padding:6px 0 8px}
#lck .lck-h{font-size:12px;opacity:.6;padding:10px 18px 4px}
#lck .lck-it{display:flex;align-items:center;gap:10px;width:100%;text-align:left;border:0;background:transparent;font:inherit;color:inherit;padding:8px 18px;cursor:pointer}
#lck .lck-it.on{background:var(--hover,rgba(0,0,0,.06))}
#lck .lck-i{width:22px;text-align:center;flex:none}
#lck .lck-t{white-space:nowrap;overflow:hidden;text-overflow:ellipsis;flex:1 1 auto;min-width:0}
#lck .lck-s{font-size:12px;opacity:.6;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;max-width:45%;flex:0 1 auto}
#lck .lck-empty{padding:14px 18px;opacity:.7}`;
  const st = document.createElement('style'); st.textContent = css; document.head.append(st);
  const esc = s => String(s == null ? '' : s).replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const isMac = /Mac|iPhone|iPad/.test(navigator.platform || navigator.userAgent || '');
  let groupsFn = () => [], ph = '搜索…', el = null, sel = 0, flat = [], last = null;
  function ensure() {
    if (el) return;
    el = document.createElement('div'); el.id = 'lck'; el.hidden = true;
    el.innerHTML = `<div class="lck-box" role="dialog" aria-modal="true" aria-label="搜索"><div class="lck-in"><span aria-hidden="true">⌕</span><input id="lck-q" autocomplete="off" spellcheck="false"><kbd>esc</kbd></div><div class="lck-list" id="lck-list" role="listbox"></div></div>`;
    document.body.append(el);
    const q = el.querySelector('#lck-q');
    q.addEventListener('input', () => { sel = 0; draw(); });
    q.addEventListener('keydown', e => {
      if (e.key === 'ArrowDown') { e.preventDefault(); sel = Math.min(flat.length - 1, sel + 1); draw(false); }
      else if (e.key === 'ArrowUp') { e.preventDefault(); sel = Math.max(0, sel - 1); draw(false); }
      else if (e.key === 'Enter') { e.preventDefault(); pick(sel); }
      else if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); close(); }
    });
    el.addEventListener('mousedown', e => { if (e.target === el) close(); });
    el.addEventListener('click', e => { const b = e.target.closest('[data-lck]'); if (b) pick(+b.dataset.lck); });
    el.addEventListener('mousemove', e => { const b = e.target.closest('[data-lck]'); if (b && +b.dataset.lck !== sel) { sel = +b.dataset.lck; el.querySelectorAll('.lck-it').forEach(x => x.classList.toggle('on', +x.dataset.lck === sel)); } });
  }
  function draw(rebuild = true) {
    const q = el.querySelector('#lck-q').value.trim();
    if (rebuild || !last) {
      const toks = q.toLowerCase().split(/\s+/).filter(Boolean);
      let groups = [];
      try { groups = groupsFn(q, toks) || []; } catch (e) { console.error(e); }
      flat = []; last = groups.map(([l, arr]) => [l, arr.filter(Boolean).map(x => { flat.push(x); return x; })]).filter(([, a]) => a.length);
      if (sel >= flat.length) sel = Math.max(0, flat.length - 1);
    }
    let k = 0;
    const html = last.map(([l, arr]) => `<div class="lck-h">${esc(l)}</div>` + arr.map(x => { const n = k++; return `<button class="lck-it${n === sel ? ' on' : ''}" data-lck="${n}" role="option"><span class="lck-i">${esc(x.i || '')}</span><span class="lck-t">${esc(x.t)}</span>${x.s ? `<span class="lck-s">${esc(x.s)}</span>` : ''}</button>`; }).join('')).join('');
    const L = el.querySelector('#lck-list');
    L.innerHTML = html || `<div class="lck-empty">没有找到“${esc(q)}”。</div>`;
    const on = L.querySelector('.lck-it.on'); if (on) on.scrollIntoView({ block: 'nearest' });
  }
  function pick(n) { const x = flat[n]; close(); if (x && x.run) x.run(); }
  function open() { ensure(); el.hidden = false; const q = el.querySelector('#lck-q'); q.placeholder = ph; q.value = ''; sel = 0; last = null; draw(); q.focus(); }
  function close() { if (el) el.hidden = true; }
  document.addEventListener('keydown', e => {
    if ((e.metaKey || e.ctrlKey) && !e.shiftKey && !e.altKey && (e.key === 'k' || e.key === 'K')) { e.preventDefault(); if (el && !el.hidden) close(); else open(); }
  }, true);
  const hit = (toks, ...parts) => { const s = parts.join(' ').toLowerCase(); return toks.every(t => s.includes(t)); };
  window.LitCmdk = { init(fn, placeholder) { groupsFn = fn; if (placeholder) ph = placeholder; }, open, close, hit, key: isMac ? '⌘K' : 'Ctrl K' };
})();
