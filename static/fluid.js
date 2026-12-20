/* Lumina CXR – fluid interaction layer (vanilla, no deps).
   Springs are velocity-aware and interruptible; gestures use Pointer Events. */
(() => {
  "use strict";
  const $ = (s, r = document) => r.querySelector(s);
  const RM = matchMedia("(prefers-reduced-motion: reduce)");
  const MOBILE = matchMedia("(max-width: 850px)");
  const clamp = (v, a, b) => Math.min(b, Math.max(a, v));
  // Where a flick would coast to rest (UIScrollView-style exponential decay). v in px/s.
  const project = (v, rate = 0.998) => ((v / 1000) * rate) / (1 - rate);
  // Diminishing-returns drag past an edge.
  const rubber = (d, dim, c = 0.55) => (1 - 1 / ((d * c) / dim + 1)) * dim;

  /* response = undamped period (s); damping = ratio (1 = critically damped). */
  class Spring {
    constructor(x = 0) { this.x = this.t = x; this.v = 0; this.c = { response: 0.4, damping: 1 }; this.subs = []; this.raf = 0; }
    on(fn) { this.subs.push(fn); return this; }
    emit() { for (const f of this.subs) f(this.x, this.v); }
    stop() { cancelAnimationFrame(this.raf); this.raf = 0; }
    set(x) { this.stop(); this.x = this.t = x; this.v = 0; this.emit(); }
    to(t, o = {}) {
      this.t = t;
      this.c = { response: o.response ?? 0.4, damping: o.damping ?? 1 };
      if (o.v !== undefined) this.v = o.v;       // velocity handoff
      if (RM.matches) return this.set(t);        // reduced motion: no travel
      if (!this.raf) { this.last = performance.now(); this.raf = requestAnimationFrame(this.tick); }
    }
    tick = (now) => {
      const dt = Math.min((now - this.last) / 1000, 0.05); this.last = now;
      const w = (2 * Math.PI) / this.c.response, k = w * w, c = 2 * this.c.damping * w;
      const n = Math.max(1, Math.ceil(dt * 240)), h = dt / n;
      for (let i = 0; i < n; i++) { this.v += (-k * (this.x - this.t) - c * this.v) * h; this.x += this.v * h; }
      if (Math.abs(this.x - this.t) < 0.05 && Math.abs(this.v) < 0.5) { this.x = this.t; this.v = 0; this.raf = 0; }
      else this.raf = requestAnimationFrame(this.tick);
      this.emit();
    };
  }

  const tracker = () => {
    const s = [];
    return {
      add(p) { const t = performance.now(); s.push([t, p]); while (s.length > 2 && t - s[0][0] > 100) s.shift(); },
      v() {
        if (s.length < 2) return 0;
        const a = s[0], b = s[s.length - 1];
        if (performance.now() - b[0] > 80) return 0; // finger rested before release
        return b[0] > a[0] ? ((b[1] - a[1]) * 1000) / (b[0] - a[0]) : 0;
      },
    };
  };
  const flingCfg = (v) => (Math.abs(v) > 500 ? { v, damping: 0.8, response: 0.32 } : { v, damping: 1, response: 0.38 });

  /* ---------- Results bottom sheet (mobile) ---------- */
  function initSheet() {
    const sheet = $("#results-sheet"); if (!sheet) return;
    const grab = $(".sheet-grab", sheet);
    const NAMES = ["full", "half", "peek"], EXTRA = 60, PEEK = 136;
    const y = new Spring(0);
    let snaps = [0, 0, 0], si = 2, d = null, suppress = false;

    y.on((v) => {
      sheet.style.transform = `translate3d(0,${v}px,0)`;
      sheet.style.setProperty("--p", clamp(1 - v / (snaps[2] || 1), 0, 1).toFixed(3)); // outcome hint
    });
    const nearest = (p) => snaps.reduce((b, s, i) => (Math.abs(s - p) < Math.abs(snaps[b] - p) ? i : b), 0);
    const go = (i, o = {}) => {
      si = i; sheet.dataset.snap = NAMES[i]; sheet.classList.toggle("is-full", i === 0);
      grab.setAttribute("aria-expanded", String(i !== 2));
      y.to(snaps[i], o);
    };
    const layout = () => {
      if (!MOBILE.matches) { y.stop(); sheet.style.transform = ""; sheet.classList.remove("is-full"); return; }
      const vis = sheet.offsetHeight - EXTRA;
      snaps = [0, Math.max(0, vis - innerHeight * 0.52), Math.max(0, vis - PEEK)];
      sheet.dataset.snap = NAMES[si]; sheet.classList.toggle("is-full", si === 0);
      y.set(snaps[si]);
    };

    sheet.addEventListener("pointerdown", (e) => {
      if (!MOBILE.matches || e.button > 0) return;
      // Handle always drags; content drags the sheet unless the sheet is full (then it scrolls).
      if (!(e.target.closest(".sheet-grab") || (si !== 0 && e.target.closest(".sheet-scroll")))) return;
      y.stop(); // catch the sheet mid-flight, at its live value
      d = { id: e.pointerId, x0: e.clientX, y0: e.clientY, base: y.x, on: false, tr: tracker() };
      d.tr.add(e.clientY);
    });
    sheet.addEventListener("pointermove", (e) => {
      if (!d || e.pointerId !== d.id) return;
      if (!d.on) {
        if (Math.hypot(e.clientX - d.x0, e.clientY - d.y0) < 10) return; // hysteresis
        if (Math.abs(e.clientX - d.x0) > Math.abs(e.clientY - d.y0)) return end();
        d.on = true; d.y0 = e.clientY; d.base = y.x; // re-anchor: no 10px jump
        sheet.setPointerCapture(e.pointerId); sheet.classList.add("dragging");
      }
      d.tr.add(e.clientY);
      let raw = d.base + (e.clientY - d.y0);
      raw = raw < 0 ? -rubber(-raw, 220) : raw > snaps[2] ? snaps[2] + rubber(raw - snaps[2], 160) : raw;
      y.set(raw);
    });
    function end() {
      const s = d; d = null; sheet.classList.remove("dragging");
      if (!s || !s.on) { if (s) y.to(snaps[si]); return; }
      const v = s.tr.v();
      go(nearest(y.x + project(v)), flingCfg(v)); // project, then snap, with velocity handoff
      suppress = true; setTimeout(() => (suppress = false), 60);
    }
    sheet.addEventListener("pointerup", (e) => d && e.pointerId === d.id && end());
    sheet.addEventListener("pointercancel", (e) => d && e.pointerId === d.id && end());
    grab.addEventListener("click", () => { if (!suppress) go((si + 2) % 3); });
    grab.addEventListener("keydown", (e) => {
      if (e.key === "ArrowUp") { e.preventDefault(); go(Math.max(0, si - 1)); }
      if (e.key === "ArrowDown") { e.preventDefault(); go(Math.min(2, si + 1)); }
    });
    document.addEventListener("sheet-reveal", (e) => {
      if (!MOBILE.matches) return;
      if (e.detail === "results" ? si === 2 : si !== 1) go(1);
    });
    addEventListener("resize", layout); MOBILE.addEventListener("change", layout);
    layout();
  }

  /* ---------- Navigation drawer (mobile) ---------- */
  function initDrawer() {
    const side = $("#consult-sidebar,#sidebar"), scrim = $("#consult-sidebar-scrim,#sidebar-scrim");
    const openBtn = $("#consult-menu-button,#menu-button"), closeBtn = $("#consult-sidebar-close,#sidebar-close");
    if (!side || !scrim) return;
    side.style.transition = "none"; scrim.style.transition = "none"; // JS owns the motion
    const x = new Spring(-258); let W = 258, open = false, d = null;
    x.on((v) => {
      side.style.transform = `translate3d(${v}px,0,0)`;
      const p = clamp(1 + v / W, 0, 1);
      scrim.style.setProperty("--scrim", p.toFixed(3));
      scrim.style.pointerEvents = p > 0.02 ? "auto" : "none";
    });
    const go = (o, cfg = { damping: 1, response: 0.38 }) => {
      open = o; W = side.offsetWidth || 258; side.inert = !o && MOBILE.matches;
      x.to(o ? 0 : -W, cfg);
      if (o) closeBtn?.focus({ preventScroll: true });
      else if (side.contains(document.activeElement)) openBtn?.focus({ preventScroll: true });
    };
    const layout = () => {
      W = side.offsetWidth || 258;
      if (!MOBILE.matches) { x.stop(); side.style.transform = ""; side.inert = false; scrim.style.setProperty("--scrim", 0); return; }
      side.inert = !open; x.set(open ? 0 : -W);
    };
    const start = (e) => {
      if (!MOBILE.matches || !open || e.button > 0) return;
      x.stop();
      d = { id: e.pointerId, x0: e.clientX, y0: e.clientY, base: x.x, on: false, tr: tracker(), tgt: e.currentTarget };
      d.tr.add(e.clientX);
    };
    const move = (e) => {
      if (!d || e.pointerId !== d.id) return;
      if (!d.on) {
        if (Math.hypot(e.clientX - d.x0, e.clientY - d.y0) < 10) return;
        if (Math.abs(e.clientY - d.y0) > Math.abs(e.clientX - d.x0)) { d = null; return x.to(0); }
        d.on = true; d.x0 = e.clientX; d.base = x.x; d.tgt.setPointerCapture(e.pointerId);
      }
      d.tr.add(e.clientX);
      let raw = d.base + (e.clientX - d.x0);
      raw = raw > 0 ? rubber(raw, 60) : raw < -W ? -W - rubber(-W - raw, 60) : raw;
      x.set(raw);
    };
    const up = (e) => {
      if (!d || e.pointerId !== d.id) return;
      const s = d; d = null;
      if (!s.on) return go(s.tgt === scrim ? false : true); // tap scrim closes; tap drawer resumes
      const v = s.tr.v();
      go(x.x + project(v) > -W / 2, flingCfg(v));
    };
    for (const el of [side, scrim]) {
      el.addEventListener("pointerdown", start); el.addEventListener("pointermove", move);
      el.addEventListener("pointerup", up); el.addEventListener("pointercancel", up);
    }
    openBtn?.addEventListener("click", () => go(true));
    closeBtn?.addEventListener("click", () => go(false));
    side.addEventListener("click", (e) => { if (MOBILE.matches && e.target.closest(".nav-link")) go(false); });
    if (window.ResizeObserver) new ResizeObserver(layout).observe(side); // app shell is hidden until sign-in
    addEventListener("keydown", (e) => e.key === "Escape" && open && MOBILE.matches && go(false));
    addEventListener("resize", layout); MOBILE.addEventListener("change", layout);
    layout();
  }

  /* ---------- Press feedback on pointer-down ---------- */
  function initPress() {
    const SEL = ".button,.nav-link,.icon-button,.facility-card,.sheet-grab,.quick-card,.stat-card,.question-button";
    const springs = new WeakMap(); let cur = null;
    const get = (el) => {
      let s = springs.get(el);
      if (!s) { s = new Spring(1).on((v) => (el.style.transform = v === 1 ? "" : `scale(${v.toFixed(4)})`)); springs.set(el, s); }
      return s;
    };
    const end = () => {
      if (!cur) return; const el = cur.el; cur = null; delete el.dataset.pressed;
      if (!RM.matches) get(el).to(1, { response: 0.26 });
    };
    document.addEventListener("pointerdown", (e) => {
      const el = e.target.closest(SEL); if (!el || el.disabled) return;
      el.dataset.pressed = ""; cur = { el, x: e.clientX, y: e.clientY };
      if (!RM.matches) get(el).to(el.offsetWidth > 280 ? 0.985 : 0.965, { response: 0.16 }); // same frame as touch
    }, { passive: true });
    document.addEventListener("pointermove", (e) => {
      if (cur && Math.hypot(e.clientX - cur.x, e.clientY - cur.y) > 10) end(); // became a scroll/drag
    }, { passive: true });
    document.addEventListener("pointerup", end, { passive: true });
    document.addEventListener("pointercancel", end, { passive: true });
  }

  initPress(); initDrawer(); initSheet();
})();
/* ---------- MAX Clinical Backlit Edge Aura & Thoracic Contour ---------- */
(() => {
  const shell = document.getElementById("app-shell");
  const overview = document.getElementById("view-overview");
  if (!shell || !overview || document.querySelector(".cxr-ambient-stage")) return;

  const stage = document.createElement("div");
  stage.className = "cxr-ambient-stage";
  stage.setAttribute("aria-hidden", "true");
  stage.innerHTML = `
    <div class="cxr-edge-aura"></div>
<svg class="cxr-thoracic-svg" viewBox="0 0 1200 760" fill="none">
      <path d="M600 68 V228" stroke="currentColor" stroke-width="2.4" stroke-linecap="round"/>
      <path d="M593 84 H607 M592 104 H608 M592 124 H608 M592 144 H608 M592 164 H608 M592 184 H608 M593 204 H607" stroke="currentColor" stroke-width="1.3" stroke-linecap="round" opacity="0.65"/>
      <path d="M600 228 C576 250 546 270 508 296 M548 269 C520 272 492 264 468 248 M532 280 C508 312 486 350 470 398 M508 296 C476 318 444 334 412 344" stroke="currentColor" stroke-width="2" stroke-linecap="round"/>
      <path d="M600 228 C624 250 654 270 692 296 M652 269 C680 272 708 264 732 248 M668 280 C692 312 714 350 730 398 M692 296 C724 318 756 334 788 344" stroke="currentColor" stroke-width="2" stroke-linecap="round"/>
      <path d="M566 132 C504 114 420 112 332 146" stroke="currentColor" stroke-width="2.2" stroke-linecap="round"/>
      <path d="M634 132 C696 114 780 112 868 146" stroke="currentColor" stroke-width="2.2" stroke-linecap="round"/>
      <path d="M558 148 C516 142 464 166 426 226 C382 296 356 402 362 516 C366 572 396 602 448 594 C498 586 534 554 556 516 C568 494 568 456 562 414 C554 356 566 286 574 218 C578 182 574 152 558 148 Z" stroke="currentColor" stroke-width="2.4" stroke-linejoin="round"/>
      <path d="M642 148 C684 142 736 166 774 226 C818 296 844 402 838 516 C834 572 804 602 752 594 C702 586 666 554 644 516 C632 494 632 456 638 414 C646 356 634 286 626 218 C622 182 626 152 642 148 Z" stroke="currentColor" stroke-width="2.4" stroke-linejoin="round"/>
      <path d="M376 382 C432 406 494 428 558 446" stroke="currentColor" stroke-width="1.4" stroke-dasharray="6 8" stroke-linecap="round" opacity="0.75"/>
      <path d="M824 382 C768 406 706 428 642 446" stroke="currentColor" stroke-width="1.4" stroke-dasharray="6 8" stroke-linecap="round" opacity="0.75"/>
      <path d="M644 334 C704 336 762 344 816 356" stroke="currentColor" stroke-width="1.4" stroke-dasharray="6 8" stroke-linecap="round" opacity="0.65"/>
      <path d="M472 176 C418 192 372 224 344 264" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" opacity="0.78"/>
      <path d="M728 176 C782 192 828 224 856 264" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" opacity="0.78"/>
      <path d="M442 232 C384 252 338 292 314 342" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" opacity="0.78"/>
      <path d="M758 232 C816 252 862 292 886 342" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" opacity="0.78"/>
      <path d="M418 294 C358 318 314 364 296 422" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" opacity="0.78"/>
      <path d="M782 294 C842 318 886 364 904 422" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" opacity="0.78"/>
      <path d="M402 362 C344 388 304 438 292 502" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" opacity="0.72"/>
      <path d="M798 362 C856 388 896 438 908 502" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" opacity="0.72"/>
      <path d="M396 434 C346 460 314 508 308 568" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" opacity="0.62"/>
      <path d="M804 434 C854 460 886 508 892 568" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" opacity="0.62"/>
      <path d="M338 632 C424 584 514 582 600 618 C686 582 776 584 862 632" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" opacity="0.65"/>
      <path d="M236 110 H264 M250 96 V124 M936 110 H964 M950 96 V124 M236 650 H264 M250 636 V664 M936 650 H964 M950 636 V664" stroke="currentColor" stroke-width="1.4" stroke-linecap="round" opacity="0.55"/>
    </svg>
  `;
  shell.prepend(stage);

  const sync = () => shell.classList.toggle("is-overview", !overview.hidden);
  sync();
  new MutationObserver(sync).observe(overview, { attributes: true, attributeFilter: ["hidden"] });
})();
