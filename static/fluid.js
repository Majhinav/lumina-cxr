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
/* ---------- MAX Clinical Backlit Edge Aura & Illustrative Thoracic Contour ---------- */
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
      <defs>
        <radialGradient id="cxrLungFill" cx="50%" cy="46%" r="52%">
          <stop offset="0%" stop-color="currentColor" stop-opacity="0.16" />
          <stop offset="68%" stop-color="currentColor" stop-opacity="0.06" />
          <stop offset="100%" stop-color="currentColor" stop-opacity="0.0" />
        </radialGradient>
        <linearGradient id="cxrPleuraGrad" x1="0%" y1="0%" x2="0%" y2="100%">
          <stop offset="0%" stop-color="currentColor" stop-opacity="0.95" />
          <stop offset="75%" stop-color="currentColor" stop-opacity="0.7" />
          <stop offset="100%" stop-color="currentColor" stop-opacity="0.25" />
        </linearGradient>
      </defs>

      <!-- Subtle Clavicle & Thoracic Inlet Framing -->
      <path d="M562 122 C492 104 408 106 324 142" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" opacity="0.42" />
      <path d="M638 122 C708 104 792 106 876 142" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" opacity="0.42" />

      <!-- Trachea with Cartilage Rings & Carina Bifurcation -->
      <path d="M591 58 L591 218 C591 228 584 236 574 244 L518 286" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" opacity="0.85" />
      <path d="M609 58 L609 218 C609 228 616 236 626 244 L682 286" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" opacity="0.85" />
      <path d="M593 74 H607 M593 90 H607 M593 106 H607 M593 122 H607 M593 138 H607 M593 154 H607 M593 170 H607 M593 186 H607 M593 202 H607" stroke="currentColor" stroke-width="1.3" stroke-linecap="round" opacity="0.55" />

      <!-- Anatomical Right Lung (Viewer's Left: 3 Lobes + Sharp Costophrenic Angle) -->
      <path d="M558 142
               C526 136 486 156 454 202
               C412 262 378 352 368 458
               C362 518 364 562 372 586
               C398 566 442 548 492 548
               C528 548 552 556 566 566
               C572 536 568 482 562 426
               C556 368 562 292 570 218
               C574 180 572 146 558 142 Z"
            fill="url(#cxrLungFill)"
            stroke="url(#cxrPleuraGrad)"
            stroke-width="2.4"
            stroke-linejoin="round" />

      <!-- Anatomical Left Lung (Viewer's Right: 2 Lobes + Realistic Cardiac Notch) -->
      <path d="M642 142
               C674 136 714 156 746 202
               C788 262 822 352 832 458
               C838 518 836 562 828 586
               C802 566 758 548 708 548
               C684 548 666 552 654 558
               C668 524 684 484 682 444
               C680 404 654 378 638 352
               C628 334 630 284 630 218
               C630 180 628 146 642 142 Z"
            fill="url(#cxrLungFill)"
            stroke="url(#cxrPleuraGrad)"
            stroke-width="2.4"
            stroke-linejoin="round" />

      <!-- Oblique & Horizontal Interlobar Fissures -->
      <path d="M384 374 C438 408 498 442 564 474" stroke="currentColor" stroke-width="1.3" stroke-dasharray="5 7" stroke-linecap="round" opacity="0.65" />
      <path d="M398 318 C454 322 508 326 562 328" stroke="currentColor" stroke-width="1.2" stroke-dasharray="4 7" stroke-linecap="round" opacity="0.55" />
      <path d="M816 374 C762 408 702 442 644 470" stroke="currentColor" stroke-width="1.3" stroke-dasharray="5 7" stroke-linecap="round" opacity="0.65" />

      <!-- Detailed Bronchial Tree – Right Lung (Viewer's Left) -->
      <g stroke="currentColor" stroke-linecap="round" opacity="0.82">
        <!-- Upper Lobe Bronchi -->
        <path d="M542 268 C516 244 494 218 476 192" stroke-width="1.8" />
        <path d="M506 232 C484 234 462 242 442 254" stroke-width="1.3" />
        <path d="M492 214 C494 192 502 174 514 160" stroke-width="1.1" />
        <path d="M466 242 C448 260 434 282 424 304" stroke-width="1.0" opacity="0.75" />
        <!-- Middle & Lower Lobe Bronchi -->
        <path d="M518 286 C486 312 454 348 428 394" stroke-width="1.8" />
        <path d="M482 320 C452 324 424 336 400 356" stroke-width="1.3" />
        <path d="M458 352 C432 378 412 412 398 452" stroke-width="1.2" />
        <path d="M438 380 C414 422 396 472 388 526" stroke-width="1.1" opacity="0.8" />
        <path d="M498 306 C488 356 482 414 480 478" stroke-width="1.4" />
        <path d="M488 372 C468 414 454 462 446 514" stroke-width="1.1" opacity="0.8" />
        <path d="M484 416 C502 454 516 492 524 528" stroke-width="1.0" opacity="0.75" />
      </g>

      <!-- Detailed Bronchial Tree – Left Lung (Viewer's Right) -->
      <g stroke="currentColor" stroke-linecap="round" opacity="0.82">
        <!-- Upper Lobe Bronchi -->
        <path d="M658 268 C684 244 706 218 724 192" stroke-width="1.8" />
        <path d="M694 232 C716 234 738 242 758 254" stroke-width="1.3" />
        <path d="M708 214 C706 192 698 174 686 160" stroke-width="1.1" />
        <path d="M734 242 C752 260 766 282 776 304" stroke-width="1.0" opacity="0.75" />
        <!-- Lingular & Lower Lobe Bronchi -->
        <path d="M682 286 C714 312 746 348 772 394" stroke-width="1.8" />
        <path d="M718 320 C748 324 776 336 800 356" stroke-width="1.3" />
        <path d="M742 352 C768 378 788 412 802 452" stroke-width="1.2" />
        <path d="M762 380 C786 422 804 472 812 526" stroke-width="1.1" opacity="0.8" />
        <path d="M702 306 C714 356 722 414 726 478" stroke-width="1.4" />
        <path d="M714 372 C736 414 752 462 762 514" stroke-width="1.1" opacity="0.8" />
        <path d="M720 416 C706 454 696 492 692 524" stroke-width="1.0" opacity="0.75" />
      </g>

      <!-- Diaphragmatic Domes & Precision DICOM Registration Markers -->
      <path d="M342 612 C412 562 496 558 574 584" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" opacity="0.5" />
      <path d="M858 612 C788 562 708 560 638 584" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" opacity="0.5" />
      <path d="M248 112 H272 M260 100 V124 M928 112 H952 M940 100 V124 M248 638 H272 M260 626 V650 M928 638 H952 M940 626 V650" stroke="currentColor" stroke-width="1.3" stroke-linecap="round" opacity="0.45" />
    </svg>
  `;
  shell.prepend(stage);

  const sync = () => shell.classList.toggle("is-overview", !overview.hidden);
  sync();
  new MutationObserver(sync).observe(overview, { attributes: true, attributeFilter: ["hidden"] });
})();

