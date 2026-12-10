/* Relation graph: a small force-directed network drawn on a canvas (no external libraries).
   new KGraph(host, {onOpen(node), onPin(id, xy|null), onUnpinAll()})
   .setData({nodes:[{id, kind, label, title, color, r, pinned:[x,y]}], links:[{s, t, kind, w}]})
   .setQuery(text) · .fit() · .unpinAll() · .destroy()
   kinds: project, paper, tag, man; link kinds: pr (project–paper), rel (manual), pp (shared papers), rt (paper–tag),
   mr (manuscript–paper), mp (manuscript–project; dashed when inferred, kind mpi) */
(function () {
  'use strict';
  const CHARGE = { project: 260, man: 150, tag: 110, paper: 45 };
  const LEN = { pr: 70, rel: 150, pp: 170, rt: 55, mr: 70, mp: 110, mpi: 130 };
  const STR = { pr: .35, rel: .25, pp: .12, rt: .25, mr: .25, mp: .3, mpi: .1 };
  const hash = s => { let h = 2166136261; for (const c of String(s)) { h ^= c.codePointAt(0); h = Math.imul(h, 16777619); } return (h >>> 0) / 4294967296; };

  class KGraph {
    constructor(host, opts) {
      this.opts = opts || {};
      this.root = document.createElement('div'); this.root.className = 'kg-root';
      this.canvas = document.createElement('canvas'); this.canvas.className = 'kg-canvas';
      this.tip = document.createElement('div'); this.tip.className = 'kg-tip'; this.tip.hidden = true;
      this.root.append(this.canvas, this.tip);
      host.append(this.root);
      this.nodes = []; this.links = []; this.byId = new Map(); this.adj = new Map();
      this.cam = { x: 0, y: 0, k: 1 }; this.fitted = false; this.alpha = 0; this.raf = 0;
      this.hover = null; this.drag = null; this.query = ''; this.match = null; this.colors = null;
      this.bind();
      this.ro = new ResizeObserver(() => this.resize()); this.ro.observe(this.root);
      this.mo = new MutationObserver(() => { this.colors = null; this.draw(); });
      this.mo.observe(document.documentElement, { attributes: true, attributeFilter: ['data-theme', 'class'] });
      this.mq = matchMedia('(prefers-color-scheme: dark)'); this.onScheme = () => { this.colors = null; this.draw(); };
      this.mq.addEventListener && this.mq.addEventListener('change', this.onScheme);
      this.resize();
    }
    attach(host) { if (this.root.parentNode !== host) host.append(this.root); this.resize(); }
    destroy() { cancelAnimationFrame(this.raf); this.ro.disconnect(); this.mo.disconnect(); this.mq.removeEventListener && this.mq.removeEventListener('change', this.onScheme); this.root.remove(); }

    setData({ nodes, links }) {
      const old = this.byId;
      this.byId = new Map(); this.adj = new Map();
      this.nodes = nodes.map(n => {
        const o = old.get(n.id), m = Object.assign({}, n);
        if (n.pinned) { m.x = n.pinned[0]; m.y = n.pinned[1]; m.fx = m.x; m.fy = m.y; }
        else if (o) { m.x = o.x; m.y = o.y; m.vx = o.vx; m.vy = o.vy; if (o.held) { m.fx = o.fx; m.fy = o.fy; m.held = true; } }
        m.vx = m.vx || 0; m.vy = m.vy || 0;
        this.byId.set(m.id, m); this.adj.set(m.id, new Set());
        return m;
      });
      this.links = links.filter(l => this.byId.has(l.s) && this.byId.has(l.t) && l.s !== l.t).map(l => Object.assign({}, l, { a: this.byId.get(l.s), b: this.byId.get(l.t) }));
      for (const l of this.links) { this.adj.get(l.s).add(l.t); this.adj.get(l.t).add(l.s); }
      // new nodes start next to a placed neighbour (or on a ring), at a position fixed by their id, so layouts repeat
      const placed = n => n.x != null;
      for (let pass = 0; pass < 3; pass++) for (const n of this.nodes) {
        if (placed(n)) continue;
        const nb = [...this.adj.get(n.id)].map(id => this.byId.get(id)).find(placed);
        const a = hash(n.id) * Math.PI * 2, r = nb ? 30 + 30 * hash(n.id + 'r') : (pass < 2 ? null : 200 + 200 * hash(n.id + 'r'));
        if (r == null) continue;
        n.x = (nb ? nb.x : 0) + Math.cos(a) * r; n.y = (nb ? nb.y : 0) + Math.sin(a) * r;
      }
      if (this.match) this.setQuery(this.query);
      this.heat(old.size ? .5 : 1);
      return this;
    }

    /* ---------- simulation ---------- */
    heat(a) { this.alpha = Math.max(this.alpha, a); if (!this.raf) this.raf = requestAnimationFrame(() => this.loop()); }
    loop() {
      this.raf = 0;
      for (let i = 0; i < 2 && this.alpha > .004; i++) this.tick();
      if (!this.fitted && (this.alpha < .08 || this.ticks > 400)) { this.fitted = true; this.fit(true); }
      this.draw();
      if (this.alpha > .004 || this.drag) this.raf = requestAnimationFrame(() => this.loop());
    }
    tick() {
      const N = this.nodes, a = this.alpha; this.ticks = (this.ticks || 0) + 1;
      for (let i = 0; i < N.length; i++) {
        const p = N[i], qp = CHARGE[p.kind] || 50;
        for (let j = i + 1; j < N.length; j++) {
          const q = N[j]; let dx = q.x - p.x, dy = q.y - p.y, d2 = dx * dx + dy * dy;
          if (d2 > 360000) continue;
          if (d2 < 1) { dx = hash(p.id + q.id) - .5; dy = hash(q.id + p.id) - .5; d2 = 1; }
          const f = Math.sqrt(qp * (CHARGE[q.kind] || 50)) * a / Math.max(d2, 64);
          p.vx -= dx * f; p.vy -= dy * f; q.vx += dx * f; q.vy += dy * f;
        }
      }
      for (const l of this.links) {
        const { a: s, b: t } = l, dx = t.x - s.x, dy = t.y - s.y, d = Math.max(1, Math.sqrt(dx * dx + dy * dy));
        const L = (LEN[l.kind] || 80) / (l.kind === 'pp' ? Math.min(2, 1 + Math.log2(l.w || 1) / 3) : 1);
        const k = (d - L) / d * (STR[l.kind] || .2) * a, ds = this.adj.get(s.id).size, dt = this.adj.get(t.id).size, bs = dt / (ds + dt);
        t.vx -= dx * k * bs; t.vy -= dy * k * bs; s.vx += dx * k * (1 - bs); s.vy += dy * k * (1 - bs);
      }
      for (const n of N) {
        n.vx -= n.x * .012 * a; n.vy -= n.y * .012 * a;
        if (n.fx != null) { n.x = n.fx; n.y = n.fy; n.vx = n.vy = 0; continue; }
        n.vx *= .55; n.vy *= .55;
        const sp = Math.hypot(n.vx, n.vy); if (sp > 40) { n.vx *= 40 / sp; n.vy *= 40 / sp; }   // keep a bad start from flinging nodes away
        n.x += n.vx; n.y += n.vy;
      }
      this.alpha *= .975;
    }

    /* ---------- view ---------- */
    resize() {
      const r = this.root.getBoundingClientRect(), d = devicePixelRatio || 1;
      if (!r.width || !r.height) return;
      this.W = r.width; this.H = r.height;
      this.canvas.width = Math.round(r.width * d); this.canvas.height = Math.round(r.height * d);
      this.canvas.style.width = r.width + 'px'; this.canvas.style.height = r.height + 'px';
      this.draw();
    }
    fit(quiet) {
      const N = this.nodes.filter(n => n.x != null); if (!N.length || !this.W) return;
      let x0 = Infinity, x1 = -Infinity, y0 = Infinity, y1 = -Infinity;
      for (const n of N) { x0 = Math.min(x0, n.x); x1 = Math.max(x1, n.x); y0 = Math.min(y0, n.y); y1 = Math.max(y1, n.y); }
      const k = Math.min(2.2, Math.max(.15, Math.min(this.W / (x1 - x0 + 120), this.H / (y1 - y0 + 120))));
      this.cam = { x: (x0 + x1) / 2, y: (y0 + y1) / 2, k };
      if (!quiet) this.draw();
    }
    center(id, k) { const n = this.byId.get(id); if (!n) return; this.cam = { x: n.x, y: n.y, k: Math.max(this.cam.k, k || 1.4) }; this.draw(); }
    toScreen(x, y) { return [(x - this.cam.x) * this.cam.k + this.W / 2, (y - this.cam.y) * this.cam.k + this.H / 2]; }
    toWorld(sx, sy) { return [(sx - this.W / 2) / this.cam.k + this.cam.x, (sy - this.H / 2) / this.cam.k + this.cam.y]; }
    pick(sx, sy) {
      const [x, y] = this.toWorld(sx, sy); let best = null, bd = Infinity;
      for (const n of this.nodes) { if (n.hidden) continue; const d = Math.hypot(n.x - x, n.y - y), r = (n.r || 5) + 5 / this.cam.k; if (d < r && d < bd) { best = n; bd = d; } }
      return best;
    }
    setQuery(q) {
      this.query = q = String(q || '').trim().toLowerCase();
      this.match = q ? new Set(this.nodes.filter(n => (n.label + ' ' + (n.title || '')).toLowerCase().includes(q)).map(n => n.id)) : null;
      this.draw();
      return this.match ? [...this.match] : [];
    }
    unpinAll() { for (const n of this.nodes) { n.fx = n.fy = null; n.pinned = null; n.held = false; } this.heat(.8); }

    /* ---------- drawing ---------- */
    palette() {
      if (this.colors) return this.colors;
      const cs = getComputedStyle(document.documentElement), v = (k, d) => (cs.getPropertyValue(k) || '').trim() || d;
      return (this.colors = { ink: v('--ink', '#16171A'), ink2: v('--ink2', 'rgba(22,23,26,.6)'), ink3: v('--ink3', 'rgba(22,23,26,.36)'), line: v('--line', 'rgba(22,23,26,.08)'),
        accent: v('--accent', '#2F6BEB'), bg: v('--bg', '#fff'), card: v('--card', '#fff'), tag: v('--c-purple', '#B8A8F4'), man: v('--c-peach', '#F6AA84') });
    }
    draw() {
      const ctx = this.canvas.getContext('2d'); if (!ctx || !this.W) return;
      const C = this.palette(), d = devicePixelRatio || 1, k = this.cam.k;
      ctx.setTransform(d, 0, 0, d, 0, 0); ctx.clearRect(0, 0, this.W, this.H);
      ctx.translate(this.W / 2, this.H / 2); ctx.scale(k, k); ctx.translate(-this.cam.x, -this.cam.y);
      const focus = this.hover ? new Set([this.hover.id, ...this.adj.get(this.hover.id)]) : null;
      const lit = n => (!focus || focus.has(n.id)) && (!this.match || this.match.has(n.id) || (focus && focus.has(n.id)));
      // links
      for (const l of this.links) {
        const on = (!focus || (focus.has(l.s) && focus.has(l.t) && (l.s === this.hover.id || l.t === this.hover.id))) && (!this.match || this.match.has(l.s) || this.match.has(l.t));
        ctx.globalAlpha = on ? (l.kind === 'rel' ? .9 : focus ? .85 : .5) : .07;
        ctx.strokeStyle = l.kind === 'rel' ? C.accent : (focus && on ? C.ink2 : C.ink3);
        ctx.lineWidth = (l.kind === 'pp' ? 1 + Math.log2(l.w || 1) : l.kind === 'rel' ? 2 : .8) / Math.sqrt(k);
        ctx.setLineDash(l.kind === 'mpi' ? [6 / k, 5 / k] : []);
        ctx.beginPath(); ctx.moveTo(l.a.x, l.a.y); ctx.lineTo(l.b.x, l.b.y); ctx.stroke();
      }
      ctx.setLineDash([]);
      // nodes
      for (const n of this.nodes) {
        const on = lit(n), r = n.r || 5;
        ctx.globalAlpha = on ? 1 : .14;
        ctx.fillStyle = n.color || (n.kind === 'tag' ? C.tag : n.kind === 'man' ? C.man : C.ink3);
        ctx.beginPath();
        if (n.kind === 'man') { const s = r * 1.7; roundRect(ctx, n.x - s / 2, n.y - s / 2, s, s, s * .25); }
        else if (n.kind === 'tag') { ctx.moveTo(n.x, n.y - r * 1.25); ctx.lineTo(n.x + r * 1.25, n.y); ctx.lineTo(n.x, n.y + r * 1.25); ctx.lineTo(n.x - r * 1.25, n.y); ctx.closePath(); }
        else ctx.arc(n.x, n.y, r, 0, Math.PI * 2);
        ctx.fill();
        if (n.kind === 'project') { ctx.lineWidth = 2 / k; ctx.strokeStyle = C.bg; ctx.stroke(); }
        if (n.fx != null) { ctx.fillStyle = C.ink2; ctx.beginPath(); ctx.arc(n.x + r * .75, n.y - r * .75, Math.max(1.6, 2.2 / k), 0, Math.PI * 2); ctx.fill(); }
        if (this.match && this.match.has(n.id)) { ctx.globalAlpha = 1; ctx.lineWidth = 2.5 / k; ctx.strokeStyle = C.accent; ctx.beginPath(); ctx.arc(n.x, n.y, r + 4 / k, 0, Math.PI * 2); ctx.stroke(); }
      }
      // labels: projects and manuscripts always, tags from medium zoom, papers when zoomed in or highlighted
      ctx.textAlign = 'center'; ctx.textBaseline = 'top';
      for (const n of this.nodes) {
        const hl = (focus && focus.has(n.id)) || (this.match && this.match.has(n.id));
        const show = n.kind === 'project' || n.kind === 'man' || (n.kind === 'tag' && k > .55) || (n.kind === 'paper' && k > 1.6) || hl;
        if (!show || !n.label) continue;
        const on = lit(n);
        ctx.globalAlpha = on ? (n.kind === 'paper' && !hl ? .8 : 1) : .12;
        const fs = (n.kind === 'project' ? 13 : 11) / Math.min(k, 1.6) * (k < 1 ? 1 : 1);
        ctx.font = `${n.kind === 'project' ? 600 : 400} ${fs}px -apple-system, "PingFang SC", "Segoe UI", sans-serif`;
        const text = n.label.length > 42 ? n.label.slice(0, 40) + '…' : n.label, y = n.y + (n.r || 5) + 3 / k;
        ctx.lineWidth = 3 / k; ctx.strokeStyle = C.card; ctx.strokeText(text, n.x, y);
        ctx.fillStyle = n.kind === 'project' ? C.ink : C.ink2; ctx.fillText(text, n.x, y);
      }
      ctx.globalAlpha = 1;
    }

    /* ---------- input ---------- */
    bind() {
      const c = this.canvas, pos = e => { const r = c.getBoundingClientRect(); return [e.clientX - r.left, e.clientY - r.top]; };
      c.addEventListener('pointerdown', e => {
        if (e.button !== 0) return;
        const [sx, sy] = pos(e), n = this.pick(sx, sy);
        c.setPointerCapture(e.pointerId);
        this.drag = { n, sx, sy, cx: this.cam.x, cy: this.cam.y, moved: false };
        if (n) { this.drag.was = n.fx != null; n.fx = n.x; n.fy = n.y; }
      });
      c.addEventListener('pointermove', e => {
        const [sx, sy] = pos(e), g = this.drag;
        if (g) {
          if (Math.hypot(sx - g.sx, sy - g.sy) > 4) g.moved = true;
          if (g.n) { const [x, y] = this.toWorld(sx, sy); g.n.fx = x; g.n.fy = y; g.n.x = x; g.n.y = y; if (g.moved) this.heat(.25); else this.draw(); }
          else { this.cam.x = g.cx - (sx - g.sx) / this.cam.k; this.cam.y = g.cy - (sy - g.sy) / this.cam.k; this.draw(); }
          return;
        }
        const n = this.pick(sx, sy);
        if (n !== this.hover) { this.hover = n; c.style.cursor = n ? 'pointer' : 'grab'; this.draw(); }
        if (n) { this.tip.textContent = n.title || n.label; this.tip.hidden = false; this.tip.style.left = Math.min(sx + 14, this.W - 260) + 'px'; this.tip.style.top = (sy + 14) + 'px'; }
        else this.tip.hidden = true;
      });
      const end = e => {
        const g = this.drag; this.drag = null; if (!g) return;
        if (g.n) {
          if (g.moved) { g.n.held = true; this.opts.onPin && this.opts.onPin(g.n.id, [Math.round(g.n.x), Math.round(g.n.y)]); }
          else { if (!g.was) g.n.fx = g.n.fy = null; if (!e.ctrlKey) this.opts.onOpen && this.opts.onOpen(g.n, e); }
        }
      };
      c.addEventListener('pointerup', end); c.addEventListener('pointercancel', end);
      c.addEventListener('pointerleave', () => { if (!this.drag && this.hover) { this.hover = null; this.tip.hidden = true; this.draw(); } });
      c.addEventListener('contextmenu', e => {   // right-click (or ctrl-click) a pinned node to let it float again
        const [sx, sy] = pos(e), n = this.pick(sx, sy);
        if (n) e.preventDefault();
        if (n && n.fx != null) { n.fx = n.fy = null; n.pinned = null; n.held = false; this.opts.onPin && this.opts.onPin(n.id, null); this.heat(.3); }
      });
      c.addEventListener('wheel', e => {
        e.preventDefault();
        const [sx, sy] = pos(e), [wx, wy] = this.toWorld(sx, sy);
        const f = Math.exp(-(e.ctrlKey ? e.deltaY * 3 : e.deltaY) / 500);
        this.cam.k = Math.min(6, Math.max(.08, this.cam.k * f));
        this.cam.x = wx - (sx - this.W / 2) / this.cam.k; this.cam.y = wy - (sy - this.H / 2) / this.cam.k;
        this.draw();
      }, { passive: false });
      let g0 = 1; // Safari trackpad pinch
      c.addEventListener('gesturestart', e => { e.preventDefault(); g0 = 1; });
      c.addEventListener('gesturechange', e => { e.preventDefault(); this.cam.k = Math.min(6, Math.max(.08, this.cam.k * e.scale / g0)); g0 = e.scale; this.draw(); });
    }
  }
  function roundRect(ctx, x, y, w, h, r) { ctx.moveTo(x + r, y); ctx.arcTo(x + w, y, x + w, y + h, r); ctx.arcTo(x + w, y + h, x, y + h, r); ctx.arcTo(x, y + h, x, y, r); ctx.arcTo(x, y, x + w, y, r); ctx.closePath(); }
  window.KGraph = KGraph;
})();
