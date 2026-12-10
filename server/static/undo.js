/* Recent changes (journal): an undo bar after a deletion or a confirmed batch, and a list of recent changes.
   LitUndo.show(journalId, message) · LitUndo.open() · pages may set window.__litPull to reload their data. */
(function () {
  'use strict';
  const css = `
.lu-bar{position:fixed;left:50%;bottom:22px;transform:translateX(-50%);z-index:90;display:flex;align-items:center;gap:12px;background:#17181B;color:#fff;font-size:13px;padding:8px 8px 8px 16px;border-radius:999px;box-shadow:0 10px 28px rgba(0,0,0,.25);max-width:min(640px,92vw)}
.lu-bar span{overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.lu-bar button{border:0;border-radius:999px;background:#fff;color:#17181B;font:inherit;font-weight:600;padding:5px 14px;cursor:pointer;flex:none}
.lu-bar button.x{background:transparent;color:rgba(255,255,255,.6);font-weight:400;padding:5px 8px}
.lu-ov{position:fixed;inset:0;z-index:95;background:rgba(10,10,12,.35);display:flex;align-items:flex-start;justify-content:center;padding:8vh 16px}
.lu-box{width:min(640px,100%);max-height:80vh;overflow:auto;background:var(--card,#fff);color:var(--ink,#17181B);border-radius:18px;box-shadow:0 24px 60px rgba(0,0,0,.3);padding:18px 20px 12px;font-size:13.5px}
.lu-box h3{margin:0 0 4px;font-size:16px}
.lu-box .sub{color:var(--ink3,#8a8a8a);font-size:12.5px;margin:0 0 12px;line-height:1.5}
.lu-it{display:flex;gap:12px;align-items:flex-start;padding:10px 0;border-top:1px solid var(--line,rgba(0,0,0,.08))}
.lu-it .m{flex:1;min-width:0}.lu-it .t{color:var(--ink3,#8a8a8a);font-size:12px;margin-top:2px}
.lu-it .d{color:var(--ink2,#555);font-size:12px;margin-top:4px;line-height:1.5}
.lu-it button{flex:none;border:1px solid var(--line,rgba(0,0,0,.12));background:var(--card,#fff);color:inherit;border-radius:9px;font:inherit;font-size:12.5px;padding:4px 12px;cursor:pointer}
.lu-it button:disabled{opacity:.45;cursor:default}
.lu-it.done .lb{text-decoration:line-through;color:var(--ink3,#8a8a8a)}
.lu-close{float:right;border:0;background:transparent;font-size:20px;line-height:1;color:var(--ink3,#888);cursor:pointer}`;
  const st = document.createElement('style'); st.textContent = css; document.head.append(st);
  const esc = s => String(s == null ? '' : s).replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[c]);
  const H = { 'Content-Type': 'application/json', 'X-Litlib': '1' };
  async function call(path, body) {
    const r = await fetch(path, body === undefined ? { headers: H, cache: 'no-store' } : { method: 'POST', headers: H, body: JSON.stringify(body) });
    let b = {}; try { b = await r.json(); } catch (_) { }
    if (!r.ok) throw new Error(b.error || 'HTTP ' + r.status);
    return b;
  }
  const reload = () => { try { window.__litPull && window.__litPull(); } catch (_) { } };
  function result(r) {
    const s = r.skipped && r.skipped.length;
    return `已撤销「${r.label}」：恢复 ${r.restored} 项${s ? `；${s} 项之后又被改过，保持现状（${r.skipped.slice(0, 3).join('、')}${s > 3 ? ' 等' : ''}）` : ''}`;
  }
  let bar = null, barT = 0;
  function show(jid, msg) {
    if (!jid) return;
    if (bar) bar.remove();
    bar = document.createElement('div'); bar.className = 'lu-bar'; bar.setAttribute('role', 'status');
    bar.innerHTML = `<span>${esc(msg)}</span><button type="button">撤销</button><button type="button" class="x" aria-label="关闭">✕</button>`;
    const [u, x] = bar.querySelectorAll('button'), b = bar;
    u.onclick = async () => { u.disabled = true; try { const r = await call(`/api/journal/${jid}/undo`, {}); b.querySelector('span').textContent = result(r); u.remove(); reload(); clearTimeout(barT); barT = setTimeout(() => b.remove(), 6000); } catch (e) { b.querySelector('span').textContent = '没有撤销：' + e.message; u.remove(); } };
    x.onclick = () => b.remove();
    document.body.append(bar);
    clearTimeout(barT); barT = setTimeout(() => { if (bar === b) b.remove(); }, 12000);
  }
  const when = t => { const d = new Date(t * 1000), n = new Date(); return (d.toDateString() === n.toDateString() ? '今天 ' : d.toLocaleDateString('sv-SE') + ' ') + d.toLocaleTimeString('zh-CN', { hour: '2-digit', minute: '2-digit' }); };
  async function open() {
    const ov = document.createElement('div'); ov.className = 'lu-ov';
    ov.innerHTML = `<div class="lu-box" role="dialog" aria-modal="true" aria-label="最近改动"><button class="lu-close" aria-label="关闭">×</button><h3>最近改动</h3>
<p class="sub">删除和 Agent 确认的批量改动都记在这里，可以逐条撤销。撤销只恢复之后没再被改过的条目；普通的字段编辑不记录。</p><div class="lu-list">正在读取…</div></div>`;
    const close = () => { ov.remove(); document.removeEventListener('keydown', onKey, true); };
    const onKey = e => { if (e.key === 'Escape') { e.stopPropagation(); close(); } };
    document.addEventListener('keydown', onKey, true);
    ov.addEventListener('click', e => { if (e.target === ov || e.target.closest('.lu-close')) close(); });
    document.body.append(ov);
    const list = ov.querySelector('.lu-list');
    try {
      const j = (await call('/api/journal')).journal || [];
      list.innerHTML = j.length ? j.map(x => `<div class="lu-it${x.undone ? ' done' : ''}" data-j="${x.id}"><div class="m"><div class="lb">${esc(x.label)}</div><div class="t">${when(x.t)}${x.undone ? ' · 已撤销' : ''}</div>${x.n > 1 ? `<div class="d">${x.items.map(esc).join('<br>')}${x.n > x.items.length ? `<br>…共 ${x.n} 项` : ''}</div>` : ''}</div><button type="button"${x.undone ? ' disabled' : ''}>${x.undone ? '已撤销' : '撤销'}</button></div>`).join('') : '<p class="sub">还没有记录。</p>';
    } catch (e) { list.textContent = '读不到最近改动：' + e.message; }
    list.addEventListener('click', async e => {
      const b = e.target.closest('button'); if (!b) return;
      const it = b.closest('[data-j]'); b.disabled = true;
      try { const r = await call(`/api/journal/${it.dataset.j}/undo`, {}); it.classList.add('done'); b.textContent = '已撤销'; it.querySelector('.t').textContent += ' · ' + result(r); reload(); }
      catch (err) { b.disabled = false; it.querySelector('.t').textContent += ' · 没有撤销：' + err.message; }
    });
  }
  window.LitUndo = { show, open };
})();
