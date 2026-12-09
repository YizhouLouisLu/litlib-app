/* PDF reader: pdf.js components plus the library's data (reading position, notes, equation cards). */
const V = '6.5.438';
const $ = s => document.querySelector(s);
const esc = s => String(s == null ? '' : s).replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[c]);
const params = new URLSearchParams(location.search);
const paperId = params.get('id') || '';
const startPage = parseInt(params.get('page') || '', 10) || 0;
const DEPTH = [['unread', '未读'], ['abstract', '只读摘要'], ['read', '通读'], ['eqcheck', '方程查过'], ['rederived', '已重推']];
const EQS = { copied: '抄录', checked: '检查过', rederived: '重推过' };

async function api(path, opt = {}) {
  const h = { 'X-Litlib': '1' };
  if (opt.body !== undefined) h['Content-Type'] = 'application/json';
  const r = await fetch(path, { method: opt.method || 'GET', headers: h, cache: 'no-store', keepalive: !!opt.keepalive,
    body: opt.body === undefined ? undefined : JSON.stringify(opt.body) });
  let b = {}; try { b = await r.json() } catch (_) { }
  if (!r.ok) throw new Error(b.error || 'HTTP ' + r.status);
  return b;
}
let msgT;
function say(t, bad) { const m = $('#msg'); m.textContent = t; m.className = bad ? 'bad' : ''; m.hidden = false; clearTimeout(msgT); msgT = setTimeout(() => m.hidden = true, bad ? 5000 : 1800) }
function fatal(html) { $('#viewerContainer').innerHTML = `<div class="fatal"><div>${html}</div></div>` }
const pdfUrl = rel => '/pdf/' + String(rel).split('/').map(encodeURIComponent).join('/');

let paper = null, pdfDoc = null, viewer = null, linkService = null, eventBus = null, lastLoc = null;

/* ---------------- start ---------------- */
(async function main() {
  if (!paperId && !params.get('file')) return fatal('没有指定要打开的文献。');
  let rel = params.get('file') || '';
  if (paperId) {
    try { paper = (await api('/api/doc/papers/' + encodeURIComponent(paperId))).doc } catch (e) { return fatal('读不到这条文献：' + esc(e.message)) }
    rel = paper.pdfPath || '';
    document.title = paper.title || paper.key || 'PDF';
    $('#title').textContent = document.title;
    if (!rel) return fatal('这条文献还没有关联本地 PDF。');
  } else $('#panelBtn').hidden = true;
  $('#sysLink').href = pdfUrl(rel);
  let lib, comp;
  try {
    lib = await import('/static/pdfjs/pdf.min.mjs?v=' + V);
    globalThis.pdfjsLib = globalThis.pdfjsLib || lib;
    comp = await import('/static/pdfjs/web/pdf_viewer.mjs?v=' + V);
  } catch (e) {
    return fatal(`这个系统版本的网页引擎载入不了 PDF 阅读器（${esc(e.message)}）。<br><a href="${esc(pdfUrl(rel))}">用系统阅读器打开</a>`);
  }
  lib.GlobalWorkerOptions.workerSrc = '/static/pdfjs/pdf.worker.min.mjs?v=' + V;
  eventBus = new comp.EventBus();
  linkService = new comp.PDFLinkService({ eventBus, externalLinkTarget: comp.LinkTarget.BLANK });
  const findController = new comp.PDFFindController({ eventBus, linkService });
  viewer = new comp.PDFViewer({ container: $('#viewerContainer'), viewer: $('#viewer'), eventBus, linkService, findController,
    removePageBorders: false, supportsPinchToZoom: true });
  linkService.setViewer(viewer);
  wrapLinks();
  bindEvents();
  if (paper) setupPanel();
  try {
    pdfDoc = await lib.getDocument({ url: pdfUrl(rel), cMapUrl: '/static/pdfjs/cmaps/', cMapPacked: true,
      standardFontDataUrl: '/static/pdfjs/standard_fonts/', wasmUrl: '/static/pdfjs/wasm/', iccUrl: '/static/pdfjs/iccs/' }).promise;
  } catch (e) {
    let info = {}; try { info = await api('/api/info') } catch (_) { }
    if (info.pdfDirExists === false) return fatal(`PDF 文件夹现在不可用：${esc(info.pdfDir || '')}<br>外置硬盘或网络盘连上后再打开。`);
    return fatal(`打不开这份 PDF：${esc(e.message)}<br><a href="${esc(pdfUrl(rel))}">用系统阅读器打开</a>`);
  }
  viewer.setDocument(pdfDoc);
  linkService.setDocument(pdfDoc, null);
  $('#pageCount').textContent = '/ ' + pdfDoc.numPages;
  buildOutline();
})();

/* ---------------- jump history ---------------- */
const backStack = [], fwdStack = [];
const sameLoc = (a, b) => a && b && a.pageNumber === b.pageNumber && Math.abs((a.top || 0) - (b.top || 0)) < 30;
function here() {
  const l = lastLoc || { pageNumber: viewer.currentPageNumber, top: null, left: null };
  return { pageNumber: l.pageNumber, top: l.top, left: l.left };
}
function remember() {
  if (!viewer || !viewer.pagesCount) return;
  const h = here();
  if (!sameLoc(backStack[backStack.length - 1], h)) backStack.push(h);
  if (backStack.length > 100) backStack.shift();
  fwdStack.length = 0;
  paintHistory();
}
function goLoc(l) {
  viewer.scrollPageIntoView({ pageNumber: l.pageNumber, destArray: l.top == null ? null : [null, { name: 'XYZ' }, l.left, l.top, null], allowNegativeOffset: true });
}
function back() { if (!backStack.length) return; fwdStack.push(here()); goLoc(backStack.pop()); paintHistory() }
function fwd() { if (!fwdStack.length) return; backStack.push(here()); goLoc(fwdStack.pop()); paintHistory() }
function paintHistory() {
  $('#backBtn').disabled = !backStack.length; $('#fwdBtn').disabled = !fwdStack.length;
  const p = $('#backPill'), t = backStack[backStack.length - 1];
  p.hidden = !t;
  if (t) { p.textContent = `↩ 回到第 ${t.pageNumber} 页`; p.title = `⌘[ 或 ⌥← 回跳；共 ${backStack.length} 层` }
}
function goPage(n) { n = Math.max(1, Math.min(pdfDoc.numPages, n | 0)); if (n === viewer.currentPageNumber) return; remember(); viewer.currentPageNumber = n }

// every link, outline entry and page jump goes through the link service: record where we were first
const destByHref = new Map();
function wrapLinks() {
  for (const m of ['goToDestination', 'goToPage', 'goToXY']) {
    if (typeof linkService[m] !== 'function') continue;
    const orig = linkService[m].bind(linkService);
    linkService[m] = (...a) => { remember(); return orig(...a) };
  }
  const hash = linkService.getDestinationHash.bind(linkService);
  linkService.getDestinationHash = d => { const h = hash(d); destByHref.set(h, d); return h };
}

/* ---------------- events ---------------- */
let saveT = null;
function bindEvents() {
  eventBus.on('pagesinit', restorePosition);
  eventBus.on('pagechanging', e => { $('#pageNo').value = e.pageNumber; markThumb(e.pageNumber) });
  eventBus.on('scalechanging', e => paintZoom(e.presetValue || String(e.scale)));
  eventBus.on('updateviewarea', e => { lastLoc = e.location; clearTimeout(saveT); saveT = setTimeout(savePosition, 1200) });
  eventBus.on('updatefindmatchescount', e => paintFind(e.matchesCount));
  eventBus.on('updatefindcontrolstate', e => paintFind(e.matchesCount, e.state));
  addEventListener('pagehide', () => savePosition(true));

  $('#bar').addEventListener('click', e => { const b = e.target.closest('[data-a]'); if (b) act(b.dataset.a) });
  $('#pageNo').addEventListener('keydown', e => { if (e.key === 'Enter') { goPage(parseInt(e.target.value, 10) || 1); $('#viewerContainer').focus() } else if (e.key === 'Escape') { e.target.value = viewer.currentPageNumber; $('#viewerContainer').focus() } });
  $('#zoom').addEventListener('change', e => { if (e.target.value !== 'custom') viewer.currentScaleValue = e.target.value; $('#viewerContainer').focus() });
  const fi = $('#findInput');
  fi.addEventListener('input', () => find(''));
  fi.addEventListener('keydown', e => { if (e.key === 'Enter') { e.preventDefault(); find('again', e.shiftKey) } else if (e.key === 'Escape') { fi.value = ''; find(''); $('#viewerContainer').focus() } });
  $('#backPill').addEventListener('click', back);
  $('#side').addEventListener('click', e => { const t = e.target.closest('[data-tab]'); if (t) showTab(t.dataset.tab) });
  $('#help').addEventListener('click', e => { if (e.target.id === 'help') $('#help').hidden = true });

  addEventListener('keydown', onKey, true);
  // pinch on a trackpad arrives as ctrl+wheel (Chromium) or gesture events (WebKit)
  $('#viewerContainer').addEventListener('wheel', e => {
    if (!e.ctrlKey && !e.metaKey) return;
    e.preventDefault();
    viewer.updateScale({ scaleFactor: Math.exp(-e.deltaY / 120), origin: [e.clientX, e.clientY], drawingDelay: 300 });
  }, { passive: false });
  let g0 = 1;
  document.addEventListener('gesturestart', e => { e.preventDefault(); g0 = 1 });
  document.addEventListener('gesturechange', e => { e.preventDefault(); const f = e.scale / g0; g0 = e.scale; if (viewer) viewer.updateScale({ scaleFactor: f, origin: [e.clientX, e.clientY], drawingDelay: 300 }) });
  document.addEventListener('gestureend', e => e.preventDefault());

  const vc = $('#viewerContainer');
  vc.addEventListener('mouseover', onLinkOver);
  vc.addEventListener('mouseout', e => { const a = e.target.closest('.annotationLayer a'); if (a && !a.contains(e.relatedTarget)) hidePreview() });
  vc.addEventListener('scroll', () => { hidePreview(); $('#selbar').hidden = true }, { passive: true });
  document.addEventListener('mouseup', e => setTimeout(() => onSelect(e), 0));
  document.addEventListener('mousedown', e => { if (!e.target.closest('#selbar')) $('#selbar').hidden = true });
  $('#selbar').addEventListener('mousedown', e => e.preventDefault());   // keep the selection
  $('#selbar').addEventListener('click', e => { const b = e.target.closest('[data-s]'); if (b) selAction(b.dataset.s) });
}

function act(a) {
  if (!viewer) return;
  if (a === 'zoom-in') viewer.increaseScale();
  else if (a === 'zoom-out') viewer.decreaseScale();
  else if (a === 'back') back();
  else if (a === 'fwd') fwd();
  else if (a === 'side') toggleSide();
  else if (a === 'help') $('#help').hidden = !$('#help').hidden;
  else if (a === 'panel') togglePanel();
  else if (a === 'eq-new') openEqForm({});
  else if (a === 'eq-cancel') $('#eqForm').hidden = true;
}

function onKey(e) {
  if (!viewer || e.isComposing) return;
  const t = e.target, typing = t.matches && t.matches('input,textarea,select,[contenteditable]');
  const mod = e.metaKey || e.ctrlKey, k = e.key;
  const vc = $('#viewerContainer');
  const stop = () => { e.preventDefault(); e.stopPropagation() };
  if (mod && (k === 'f' || k === 'F')) { stop(); const fi = $('#findInput'); fi.focus(); fi.select(); return }
  if (mod && (k === 'g' || k === 'G')) { stop(); find('again', e.shiftKey); return }
  if ((mod && k === '[') || (e.altKey && k === 'ArrowLeft')) { stop(); back(); return }
  if ((mod && k === ']') || (e.altKey && k === 'ArrowRight')) { stop(); fwd(); return }
  if (k === 'Escape') {
    if (!$('#help').hidden) { $('#help').hidden = true; stop(); return }
    hidePreview(); $('#selbar').hidden = true;
    return;
  }
  if (typing) return;
  if (mod && k === 'ArrowUp' || !mod && k === 'Home') { stop(); remember(); vc.scrollTop = 0; return }
  if (mod && k === 'ArrowDown' || !mod && k === 'End') { stop(); remember(); vc.scrollTop = vc.scrollHeight; return }
  if (mod && (k === '=' || k === '+')) { stop(); viewer.increaseScale(); return }
  if (mod && k === '-') { stop(); viewer.decreaseScale(); return }
  if (mod && k === '0') { stop(); viewer.currentScaleValue = 'page-width'; return }
  if (mod || e.altKey) return;
  const line = 60, screen = vc.clientHeight - 48;
  switch (k) {
    case 'ArrowDown': stop(); vc.scrollBy(0, line); break;
    case 'ArrowUp': stop(); vc.scrollBy(0, -line); break;
    case 'ArrowRight': stop(); viewer.nextPage(); break;
    case 'ArrowLeft': stop(); viewer.previousPage(); break;
    case ' ': stop(); vc.scrollBy(0, e.shiftKey ? -screen : screen); break;
    case 'PageDown': stop(); vc.scrollBy(0, screen); break;
    case 'PageUp': stop(); vc.scrollBy(0, -screen); break;
    case 'g': case 'G': stop(); $('#pageNo').focus(); $('#pageNo').select(); break;
    case '+': case '=': stop(); viewer.increaseScale(); break;
    case '-': case '_': stop(); viewer.decreaseScale(); break;
    case '0': stop(); viewer.currentScaleValue = 'page-width'; break;
    case 'o': case 'O': stop(); toggleSide('outline'); break;
    case 't': case 'T': stop(); toggleSide('thumbs'); break;
    case 'n': case 'N': if (paper) { stop(); togglePanel() } break;
    case '?': stop(); $('#help').hidden = !$('#help').hidden; break;
  }
}

function paintZoom(v) {
  const z = $('#zoom'), opt = [...z.options].find(o => o.value === String(v));
  if (opt && !opt.hidden) z.value = opt.value;
  else { const c = z.querySelector('[value=custom]'); c.textContent = Math.round(parseFloat(v) * 100) + '%'; c.hidden = false; z.value = 'custom' }
}

/* ---------------- find ---------------- */
function find(type, prev = false) {
  const query = $('#findInput').value;
  if (!query) { eventBus.dispatch('find', { source: null, type: '', query: '', highlightAll: true }); $('#findCount').textContent = ''; return }
  eventBus.dispatch('find', { source: null, type, query, caseSensitive: false, entireWord: false, highlightAll: true, findPrevious: prev, matchDiacritics: false });
}
function paintFind(c, state) {
  const q = $('#findInput').value;
  if (!q) { $('#findCount').textContent = ''; return }
  if (state === 1 || (c && c.total === 0)) { $('#findCount').textContent = '无结果'; return }
  if (c && c.total) $('#findCount').textContent = `${c.current}/${c.total}`;
}

/* ---------------- reading position ---------------- */
async function restorePosition() {
  let r = null;
  if (paperId) { try { r = (await api('/api/reading/' + encodeURIComponent(paperId))).reading } catch (_) { } }
  viewer.currentScaleValue = (r && r.scale) || 'page-width';
  if (startPage) viewer.currentPageNumber = Math.min(startPage, pdfDoc.numPages);
  else if (r && r.page <= pdfDoc.numPages) goLoc({ pageNumber: r.page, top: r.top, left: r.left });
  $('#pageNo').value = viewer.currentPageNumber;
  if (r && !startPage && r.page > 1) say(`回到上次读到的第 ${r.page} 页`);
}
let savedKey = '';
function savePosition(final) {
  if (!paperId || !lastLoc || !pdfDoc) return;
  const s = viewer.currentScaleValue;
  const body = { page: lastLoc.pageNumber, pages: pdfDoc.numPages, top: lastLoc.top, left: lastLoc.left, scale: String(s) };
  const key = JSON.stringify(body);
  if (key === savedKey) return;
  savedKey = key;
  api('/api/reading/' + encodeURIComponent(paperId), { method: 'POST', body, keepalive: !!final }).catch(() => { savedKey = '' });
}

/* ---------------- side bar: outline and thumbnails ---------------- */
let tab = 'outline';
function refit() {
  requestAnimationFrame(() => { const v = viewer && viewer.currentScaleValue; if (['page-width', 'page-fit', 'auto'].includes(v)) viewer.currentScaleValue = v });
}
function toggleSide(which) {
  const s = $('#side');
  if (which && !s.hidden && tab !== which) { showTab(which); return }
  s.hidden = !s.hidden; document.body.classList.toggle('side', !s.hidden); refit();
  $('[data-a=side]').classList.toggle('on', !s.hidden);
  if (!s.hidden) showTab(which || tab);
}
function showTab(t) {
  tab = t;
  document.querySelectorAll('#side [data-tab]').forEach(b => b.classList.toggle('on', b.dataset.tab === t));
  $('#outline').hidden = t !== 'outline'; $('#thumbs').hidden = t !== 'thumbs';
  if (t === 'thumbs') buildThumbs();
}
async function buildOutline() {
  const box = $('#outline');
  let ol = null; try { ol = await pdfDoc.getOutline() } catch (_) { }
  if (!ol || !ol.length) { box.innerHTML = '<div class="empty">这份 PDF 没有目录。</div>'; return }
  const items = [];
  const html = list => '<ul>' + list.map(it => { items.push(it); return `<li><a data-i="${items.length - 1}">${esc(it.title)}</a>${it.items && it.items.length ? html(it.items) : ''}</li>` }).join('') + '</ul>';
  box.innerHTML = html(ol);
  box.onclick = e => {
    const a = e.target.closest('a[data-i]'); if (!a) return;
    const it = items[+a.dataset.i];
    if (it.dest) linkService.goToDestination(it.dest);
    else if (it.url) window.open(it.url, '_blank');
  };
}
let thumbsBuilt = false;
function buildThumbs() {
  if (thumbsBuilt || !pdfDoc) return; thumbsBuilt = true;
  const box = $('#thumbs');
  for (let i = 1; i <= pdfDoc.numPages; i++) box.insertAdjacentHTML('beforeend', `<button class="th" data-p="${i}"><canvas width="150" height="194"></canvas>${i}</button>`);
  box.onclick = e => { const b = e.target.closest('.th'); if (b) goPage(+b.dataset.p) };
  const io = new IntersectionObserver(es => es.forEach(async en => {
    if (!en.isIntersecting) return; io.unobserve(en.target);
    const n = +en.target.dataset.p, page = await pdfDoc.getPage(n), v0 = page.getViewport({ scale: 1 });
    const ratio = devicePixelRatio || 1, vp = page.getViewport({ scale: 150 / v0.width * ratio }), c = en.target.querySelector('canvas');
    c.width = vp.width; c.height = vp.height; c.style.height = vp.height / ratio + 'px';
    page.render({ canvasContext: c.getContext('2d'), canvas: c, viewport: vp });
  }), { root: box, rootMargin: '300px' });
  box.querySelectorAll('.th').forEach(b => io.observe(b));
  markThumb(viewer.currentPageNumber);
}
function markThumb(n) {
  if (!thumbsBuilt) return;
  $('#thumbs').querySelectorAll('.th.on').forEach(b => b.classList.remove('on'));
  const b = $(`#thumbs .th[data-p="${n}"]`); if (b) { b.classList.add('on'); if (!$('#side').hidden) b.scrollIntoView({ block: 'nearest' }) }
}

/* ---------------- hover preview of link targets ---------------- */
let pvTimer = null, pvFor = null;
const pageCache = new Map();
function onLinkOver(e) {
  const a = e.target.closest('.annotationLayer a'); if (!a || a === pvFor) return;
  const d = destByHref.get(a.getAttribute('href')); if (d === undefined) return;
  pvFor = a; clearTimeout(pvTimer);
  pvTimer = setTimeout(() => showPreview(a, d).catch(() => hidePreview()), 280);
}
function hidePreview() { clearTimeout(pvTimer); pvFor = null; $('#preview').hidden = true }
async function resolveDest(d) {
  const dest = typeof d === 'string' ? await pdfDoc.getDestination(d) : d;
  if (!Array.isArray(dest)) return null;
  const ref = dest[0];
  const idx = ref && typeof ref === 'object' ? await pdfDoc.getPageIndex(ref) : Number.isInteger(ref) ? ref : null;
  if (idx == null) return null;
  const kind = dest[1] && dest[1].name;
  let top = null, left = null;
  if (kind === 'XYZ') { left = dest[2]; top = dest[3] } else if (kind === 'FitH' || kind === 'FitBH') top = dest[2]; else if (kind === 'FitR') { left = dest[2]; top = dest[5] }
  return { page: idx + 1, top, left };
}
// horizontal extent of the text on a page (PDF units), so a preview shows whole lines in one or two columns
const boundsCache = new Map();
function textBounds(n) {
  if (!boundsCache.has(n)) boundsCache.set(n, (async () => {
    const page = await pdfDoc.getPage(n), vp = page.getViewport({ scale: 1 }), tc = await page.getTextContent();
    let lo = Infinity, hi = -Infinity;
    for (const it of tc.items) { if (!it.str || !it.str.trim()) continue; const x = it.transform[4]; lo = Math.min(lo, x); hi = Math.max(hi, x + (it.width || 0)) }
    return hi > lo ? [Math.max(0, lo - 6), Math.min(vp.width, hi + 6)] : [0, vp.width];
  })());
  return boundsCache.get(n);
}
async function pageCanvas(n, scale) {
  const key = n + '@' + scale.toFixed(3);
  if (pageCache.has(key)) return pageCache.get(key);
  const p = (async () => {
    const page = await pdfDoc.getPage(n), vp = page.getViewport({ scale });
    const c = document.createElement('canvas'); c.width = Math.ceil(vp.width); c.height = Math.ceil(vp.height);
    await page.render({ canvasContext: c.getContext('2d'), canvas: c, viewport: vp }).promise;
    return { c, vp };
  })();
  pageCache.set(key, p);
  if (pageCache.size > 8) pageCache.delete(pageCache.keys().next().value);
  return p;
}
async function showPreview(a, d) {
  const t = await resolveDest(d); if (!t || pvFor !== a) return;
  const [lo, hi] = await textBounds(t.page);
  const ratio = devicePixelRatio || 1, W = Math.min(660, innerWidth - 40), H = 220;
  const s = Math.min(1.6, W / (hi - lo));                       // CSS pixels per PDF unit
  const { c, vp } = await pageCanvas(t.page, s * ratio);
  if (pvFor !== a) return;
  const vy = t.top == null ? 0 : vp.convertToViewportPoint(0, t.top)[1] / ratio;
  const pageH = vp.height / ratio, pageW = vp.width / ratio;
  const x0 = Math.max(0, Math.min(lo * s - (W - (hi - lo) * s) / 2, pageW - W)), y0 = Math.max(0, Math.min(vy - 14, pageH - H));
  const pv = $('#preview'), cv = pv.querySelector('canvas');
  cv.width = W * ratio; cv.height = H * ratio; cv.style.width = W + 'px'; cv.style.height = H + 'px';
  const ctx = cv.getContext('2d'); ctx.fillStyle = '#fff'; ctx.fillRect(0, 0, cv.width, cv.height);
  ctx.drawImage(c, x0 * ratio, y0 * ratio, W * ratio, H * ratio, 0, 0, W * ratio, H * ratio);
  pv.querySelector('.pv-cap').textContent = `第 ${t.page} 页 · 点击跳过去，⌘[ 回跳`;
  const r = a.getBoundingClientRect();
  const left = Math.min(Math.max(8, r.left - 40), innerWidth - W - 12);
  let top = r.bottom + 8;
  if (top + H + 30 > innerHeight) top = Math.max(8, r.top - H - 34);
  pv.style.left = left + 'px'; pv.style.top = top + 'px'; pv.hidden = false;
}

/* ---------------- selection: excerpt to notes, equation card ---------------- */
let selInfo = null;
function onSelect(e) {
  if (e && e.target.closest && e.target.closest('#selbar,#panel,#bar,#side')) return;
  const s = getSelection();
  if (!s || s.isCollapsed || !s.rangeCount) return;
  const range = s.getRangeAt(0), node = range.commonAncestorContainer;
  const el = node.nodeType === 1 ? node : node.parentElement;
  if (!el || !el.closest('#viewer')) return;
  const text = clean(s.toString()); if (!text) return;
  const pageEl = (range.startContainer.nodeType === 1 ? range.startContainer : range.startContainer.parentElement).closest('.page');
  const rect = range.getBoundingClientRect();
  selInfo = { text, page: pageEl ? +pageEl.dataset.pageNumber : viewer.currentPageNumber, rect, pageEl };
  const bar = $('#selbar');
  $('#selbar [data-s=note]').hidden = $('#selbar [data-s=eq]').hidden = !paper;
  bar.hidden = false;
  const bw = bar.offsetWidth;
  bar.style.left = Math.min(Math.max(8, rect.left + rect.width / 2 - bw / 2), innerWidth - bw - 8) + 'px';
  bar.style.top = (rect.top > 60 + 44 ? rect.top - 40 : rect.bottom + 8) + 'px';
}
// join the lines pdf.js puts between text spans; undo end-of-line hyphenation
const clean = t => t.replace(/­/g, '').replace(/(\w)-\s*\n\s*(?=[a-z])/g, '$1').replace(/\s*\n\s*/g, ' ').replace(/[ \t]+/g, ' ').trim();
// the equation number usually sits at the right end of the same line
function eqNumber(info) {
  const re = /\((\d+(?:\.\d+)*[a-z]?|[A-Z]\.?\d+(?:\.\d+)*[a-z]?)\)\s*$/;
  let m = info.text.match(re); if (m) return '(' + m[1] + ')';
  if (!info.pageEl) return '';
  const cy = info.rect.top + info.rect.height / 2, spans = info.pageEl.querySelectorAll('.textLayer span');
  const line = [...spans].filter(s => { const r = s.getBoundingClientRect(); return r.width && Math.abs(r.top + r.height / 2 - cy) < Math.max(10, info.rect.height / 2 + 4) })
    .sort((a, b) => a.getBoundingClientRect().left - b.getBoundingClientRect().left).map(s => s.textContent).join(' ');
  m = line.match(re); return m ? '(' + m[1] + ')' : '';
}
async function selAction(k) {
  const info = selInfo; if (!info) return;
  $('#selbar').hidden = true;
  if (k === 'copy') { try { await navigator.clipboard.writeText(info.text); say('已复制') } catch (_) { document.execCommand('copy') } return }
  if (k === 'note') {
    try {
      const r = await api('/api/paper-append/' + encodeURIComponent(paperId), { method: 'POST', body: { notes: `> ${info.text} [p.${info.page}]` } });
      paper = r.doc; paintPanel(); if ($('#panel').hidden) togglePanel(true); say('已摘到笔记（第 ' + info.page + ' 页）');
      getSelection().removeAllRanges();
    } catch (e) { say('没有写入：' + e.message, true) }
  }
  if (k === 'eq') openEqForm({ num: eqNumber(info), tex: info.text, page: info.page });
}

/* ---------------- panel: the paper's notes and equation cards ---------------- */
let notesBase = '', editing = false, mj = null;
function setupPanel() {
  $('#pDepth').innerHTML = DEPTH.map(([v, l]) => `<option value="${v}">${l}</option>`).join('');
  $('#pDepth').addEventListener('change', e => patch({ depth: e.target.value }, '已改阅读状态'));
  $('#pTags').addEventListener('change', e => patch({ tags: e.target.value.trim() }, '已保存标签'));
  const nv = $('#notesView'), ne = $('#notesEd');
  nv.addEventListener('click', e => { const a = e.target.closest('a.pgl'); if (a) { e.preventDefault(); goPage(+a.dataset.page); return } editNotes() });
  nv.addEventListener('keydown', e => { if (e.key === 'Enter') { e.preventDefault(); editNotes() } });
  ne.addEventListener('blur', () => saveNotes());
  ne.addEventListener('keydown', e => { if (e.key === 'Escape') { e.preventDefault(); ne.value = notesBase; saveNotes() } else if (e.key === 'Enter' && (e.metaKey || e.ctrlKey)) { e.preventDefault(); ne.blur() } });
  $('#notesConflict').addEventListener('click', e => { const b = e.target.closest('[data-c]'); if (b) resolveConflict(b.dataset.c) });
  $('#eqList').addEventListener('click', e => { const a = e.target.closest('a.pgl'); if (a) { e.preventDefault(); goPage(+a.dataset.page) } });
  $('#eqForm').addEventListener('submit', saveEq);
  $('#panel').addEventListener('click', e => { const b = e.target.closest('[data-a]'); if (b) act(b.dataset.a) });
  addEventListener('focus', refreshPaper);
  setInterval(() => { if (!document.hidden && !$('#panel').hidden) refreshPaper() }, 8000);
  try { if (localStorage.getItem('litlib.reader.panel') === '1') togglePanel(true) } catch (_) { }
  paintPanel();
}
function togglePanel(force) {
  const p = $('#panel'), open = force === true ? true : p.hidden;
  p.hidden = !open; document.body.classList.toggle('panel', open); $('#panelBtn').classList.toggle('on', open); refit();
  try { localStorage.setItem('litlib.reader.panel', open ? '1' : '0') } catch (_) { }
  if (open) { refreshPaper(); loadMath() }
}
async function refreshPaper() {
  if (editing || !paperId) return;
  try { const d = (await api('/api/doc/papers/' + encodeURIComponent(paperId))).doc; if (JSON.stringify(d) !== JSON.stringify(paper)) { paper = d; paintPanel() } } catch (_) { }
}
const pageLinks = s => s.replace(/\[p\.(\d{1,5})\]/g, (_, n) => `<a class="pgl" data-page="${n}" href="#">p.${n}</a>`);
function paintPanel() {
  if (!paper) return;
  $('#pTitle').textContent = paper.title || paper.key || '';
  const au = String(paper.authors || '').split(', ');
  $('#pMeta').textContent = [au.slice(0, 3).join(', ') + (au.length > 3 ? ' 等' : ''), paper.year, paper.eprint && 'arXiv:' + paper.eprint].filter(Boolean).join(' · ');
  if (document.activeElement !== $('#pDepth')) $('#pDepth').value = paper.depth || 'unread';
  if (document.activeElement !== $('#pTags')) $('#pTags').value = paper.tags || '';
  if (!editing) {
    notesBase = String(paper.notes || '');
    const nv = $('#notesView');
    nv.classList.toggle('empty', !notesBase.trim());
    nv.innerHTML = notesBase.trim() ? pageLinks(esc(notesBase)) : '点击写笔记。选中 PDF 里的文字可以直接摘过来，公式用 $…$。';
  }
  const eqs = paper.eqs || [];
  $('#eqN').textContent = eqs.length ? `(${eqs.length})` : '';
  $('#eqList').innerHTML = eqs.map(q => `<div class="eqc"><div class="top"><b>${esc(q.num || '无式号')}</b>${q.ver ? esc(q.ver) : ''}<span class="st ${esc(q.status)}">${esc(EQS[q.status] || q.status || '')}</span>${q.page ? `<a class="pgl" data-page="${+q.page}" href="#">p.${+q.page}</a>` : ''}</div>${q.tex ? `<div class="tex">$$${esc(q.tex)}$$</div>` : ''}${q.note ? `<div class="nt">${esc(q.note)}</div>` : ''}</div>`).join('') || '<div class="hint">还没有方程卡。选中 PDF 里的公式，点「建方程卡」。</div>';
  typeset();
}
function loadMath() {
  if (mj) return mj;
  window.MathJax = { tex: { inlineMath: [['$', '$'], ['\\(', '\\)']], displayMath: [['$$', '$$'], ['\\[', '\\]']], processEscapes: true }, svg: { fontCache: 'global' },
    options: { skipHtmlTags: ['script', 'noscript', 'style', 'textarea', 'pre', 'code', 'select', 'option', 'input'], enableAssistiveMml: false },
    startup: { typeset: false } };
  mj = new Promise(res => { const s = document.createElement('script'); s.src = '/static/mathjax/tex-svg-full.js'; s.async = true; s.onload = res; s.onerror = res; document.head.append(s) }).then(() => window.MathJax.startup && window.MathJax.startup.promise);
  mj.then(typeset);
  return mj;
}
function typeset() {
  const M = window.MathJax; if (!M || !M.typesetPromise || $('#panel').hidden) return;
  const els = [$('#notesView'), $('#eqList')].filter(x => /\$|\\\(|\\\[/.test(x.textContent));
  if (els.length) M.typesetPromise(els).catch(() => { });
}
function editNotes() {
  if (editing) return;
  editing = true;
  const ne = $('#notesEd'); ne.value = notesBase; ne.hidden = false; $('#notesView').hidden = true; ne.focus();
}
let pendingNotes = null;
async function saveNotes(force) {
  const ne = $('#notesEd'), mine = ne.value;
  if (mine === notesBase && !force) return closeNotes();
  try {
    const cur = String((await api('/api/doc/papers/' + encodeURIComponent(paperId))).doc.notes || '');
    if (!force && cur !== notesBase && cur !== mine) { pendingNotes = mine; $('#notesConflict').hidden = false; ne.focus(); return }
    const r = await api('/api/doc/papers/' + encodeURIComponent(paperId), { method: 'PATCH', body: { notes: mine } });
    paper.notes = mine; say('笔记已保存'); closeNotes(); void r;
  } catch (e) { say('笔记没有保存：' + e.message, true) }
}
function closeNotes() { editing = false; $('#notesEd').hidden = true; $('#notesView').hidden = false; $('#notesConflict').hidden = true; pendingNotes = null; refreshPaper().then(paintPanel) }
function resolveConflict(c) {
  if (c === 'mine') { $('#notesEd').value = pendingNotes; saveNotes(true) }
  else { $('#notesEd').value = notesBase; closeNotes() }
}
async function patch(body, ok) {
  try { await api('/api/doc/papers/' + encodeURIComponent(paperId), { method: 'PATCH', body }); Object.assign(paper, body); say(ok) } catch (e) { say('没有保存：' + e.message, true) }
}
function openEqForm(v) {
  if ($('#panel').hidden) togglePanel(true);
  const f = $('#eqForm'); f.hidden = false;
  const verGuess = (String(paper.pdfPath || '').match(/v(\d+)\.pdf$/i) || String(paper.eprint || '').match(/v(\d+)$/) || [])[1];
  f.num.value = v.num || ''; f.ver.value = verGuess ? 'v' + verGuess : '';
  f.page.value = v.page || viewer.currentPageNumber; f.tex.value = v.tex || ''; f.note.value = '';
  (v.num ? f.tex : f.num).focus();
}
async function saveEq(e) {
  e.preventDefault();
  const f = e.target, page = parseInt(f.page.value, 10);
  const eq = { num: f.num.value.trim(), ver: f.ver.value.trim(), tex: f.tex.value.trim(), note: f.note.value.trim(), status: 'copied' };
  if (page > 0) eq.page = page;
  if (!eq.num && !eq.tex) { say('式号和 LaTeX 至少填一项', true); return }
  try {
    const r = await api('/api/paper-append/' + encodeURIComponent(paperId), { method: 'POST', body: { eq } });
    paper = r.doc; f.hidden = true; paintPanel(); say('已建方程卡' + (eq.num ? ' ' + eq.num : ''));
  } catch (err) { say('没有保存：' + err.message, true) }
}
