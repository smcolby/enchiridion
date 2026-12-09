// ===== CHART KIT =====
// The build defines BUNDLE (the results in results/*.json) and ENTITIES (from content/reference.yaml)

// Read theme colors from the CSS tokens so figures follow the active theme
const C = {};
function readTokens() {
  const cs = getComputedStyle(document.documentElement);
  for (const k of ['bg', 'bg-deep', 'bg-card', 'bg-current', 'fg', 'comment', 'muted', 'cyan', 'green', 'orange', 'pink', 'purple', 'red', 'yellow']) {
    C[k.replace(/-([a-z])/g, (m, c) => c.toUpperCase())] = cs.getPropertyValue('--' + k).trim();
  }
}
const MONO = getComputedStyle(document.documentElement).getPropertyValue('--mono').trim() || 'monospace';
const SANS = getComputedStyle(document.documentElement).getPropertyValue('--sans').trim() || 'sans-serif';

// Look up an entity and its theme color
const entity = key => ENTITIES.find(e => e.key === key) || { key, label: key, color: 'fg' };
const colorOf = key => C[entity(key).color] || C.fg;

// Format a number with d decimals as the build's f0 to f3 filters do: round its shortest
// decimal form half away from zero, so a value reads the same on a canvas and in the prose
function fixed(v, d, shift = 0) {
  if (!Number.isFinite(v)) return String(v);
  const [mantissa, exp = '0'] = String(Math.abs(v)).split('e');
  const [ip, fp = ''] = mantissa.split('.');
  let all = ip + fp, point = ip.length + Number(exp) + shift;
  if (point < 0) { all = '0'.repeat(-point) + all; point = 0; }
  all = all.padEnd(point + d + 1, '0');
  let n = BigInt(all.slice(0, point + d) || '0');
  if (Number(all[point + d]) >= 5) n += 1n;
  const s = n.toString().padStart(d + 1, '0');
  return (v < 0 && n !== 0n ? '-' : '') + (d ? s.slice(0, -d) + '.' + s.slice(-d) : s);
}

// Format a fraction as a percentage, as the build's pct filter does
const pct = (v, d = 0) => fixed(v, d, 2) + '%';

// Parse a 3- or 6-digit hex color into [r, g, b] bytes
function hexRgb(hex) {
  const h = hex.replace('#', ''), v = h.length === 3 ? h.split('').map(c => c + c).join('') : h;
  const n = parseInt(v, 16);
  return [(n >> 16) & 255, (n >> 8) & 255, n & 255];
}

// Convert a hex color to rgba with the given alpha
function alpha(hex, a) {
  const [r, g, b] = hexRgb(hex);
  return `rgba(${r}, ${g}, ${b}, ${a})`;
}

// Return the theme text color (C.bgDeep or C.fg) with higher WCAG contrast on a hex fill
function contrastText(hex) {
  const lum = c => {
    const [r, g, b] = hexRgb(c).map(v => { const s = v / 255; return s <= 0.04045 ? s / 12.92 : Math.pow((s + 0.055) / 1.055, 2.4); });
    return 0.2126 * r + 0.7152 * g + 0.0722 * b;
  };
  const ratio = (a, b) => (Math.max(a, b) + 0.05) / (Math.min(a, b) + 0.05);
  const fill = lum(hex);
  const a = C.bgDeep || '#1f1f1f', b = C.fg || '#f8f8f2';
  return ratio(fill, lum(a)) >= ratio(fill, lum(b)) ? a : b;
}

// Draw text with _x subscripts, such as "σ_i"
function subText(ctx, s, x, y) {
  const parts = s.split(/_([A-Za-z0-9]+)/), font = ctx.font, align = ctx.textAlign;
  const size = parseFloat((font.match(/([\d.]+)px/) || [])[1] || '11');
  const small = font.replace(/[\d.]+px/, Math.round(size * 0.75) + 'px');
  const widths = parts.map((t, i) => { ctx.font = i % 2 ? small : font; return ctx.measureText(t).width; });
  const total = widths.reduce((a, b) => a + b, 0);
  let cx = align === 'center' ? x - total / 2 : align === 'right' ? x - total : x;
  ctx.textAlign = 'left';
  parts.forEach((t, i) => { ctx.font = i % 2 ? small : font; ctx.fillText(t, cx, y + (i % 2 ? size * 0.3 : 0)); cx += widths[i]; });
  ctx.font = font; ctx.textAlign = align;
}

// Size a canvas to its panel width at the device pixel ratio and return its context
function setup(canvas, H) {
  const par = canvas.parentElement, cs = getComputedStyle(par);
  const W = Math.max(280, Math.min(par.getBoundingClientRect().width - parseFloat(cs.paddingLeft) - parseFloat(cs.paddingRight), 690));
  const dpr = window.devicePixelRatio || 1;
  canvas.width = Math.round(W * dpr); canvas.height = Math.round(H * dpr);
  canvas.style.width = W + 'px'; canvas.style.height = H + 'px';
  canvas._w = W;
  const ctx = canvas.getContext('2d');
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  return { ctx, W };
}

// Return rounded tick values covering a range, stepping down when fewer than 3 ticks would show
function ticks(lo, hi, n) {
  const raw = (hi - lo) / n, mag = Math.pow(10, Math.floor(Math.log10(raw)));
  const steps = [1, 2, 5, 10].map(m => m * mag);
  const covering = s => { const out = []; for (let v = Math.ceil(lo / s - 1e-9) * s; v <= hi + 1e-9; v += s) out.push(+v.toFixed(6)); return out; };
  let i = steps.findIndex(s => s >= raw);
  while (i > 0 && covering(steps[i]).length < 3) i--;
  return covering(steps[i]);
}

// Compute rounded [lo, hi] axis bounds covering finite values with padding
function niceRange(values, padFrac = 0.08, step = null) {
  const finite = values.filter(Number.isFinite);
  if (!finite.length) return [0, 1];
  let lo = Math.min(...finite), hi = Math.max(...finite);
  const span = hi - lo;
  if (span === 0) {
    const bump = step && step > 0 ? step : (Math.abs(lo) * padFrac || 1);
    lo -= bump; hi += bump;
  } else {
    lo -= span * padFrac; hi += span * padFrac;
  }
  let s = step && step > 0 ? step : null;
  if (s === null) {
    const raw = (hi - lo) / 12, mag = Math.pow(10, Math.floor(Math.log10(raw)));
    s = [1, 2, 5, 10].map(m => m * mag).find(v => v >= raw) || mag;
  }
  const dec = Math.min(12, Math.max(0, -Math.floor(Math.log10(s)) + 2));
  const outLo = Math.floor(lo / s + 1e-9) * s;
  const outHi = Math.ceil(hi / s - 1e-9) * s;
  return [+outLo.toFixed(dec), +outHi.toFixed(dec)];
}

// Draw a framed plot area with grid, ticks, and axis titles; return its scales
function frame(ctx, box, xr, yr, xTitle, yTitle, opts = {}) {
  const lx = v => opts.logX ? Math.log10(v) : v;
  const xS = v => box.l + (lx(v) - lx(xr[0])) / (lx(xr[1]) - lx(xr[0])) * box.w;
  const yS = v => box.t + box.h - (v - yr[0]) / (yr[1] - yr[0]) * box.h;
  const xt = opts.xTicks || ticks(xr[0], xr[1], 4), yt = opts.yTicks || ticks(yr[0], yr[1], 4);
  ctx.strokeStyle = C.bgCurrent; ctx.lineWidth = 1;
  yt.forEach(v => { ctx.beginPath(); ctx.moveTo(box.l, yS(v)); ctx.lineTo(box.l + box.w, yS(v)); ctx.stroke(); });
  xt.forEach(v => { ctx.beginPath(); ctx.moveTo(xS(v), box.t); ctx.lineTo(xS(v), box.t + box.h); ctx.stroke(); });
  ctx.strokeStyle = C.comment;
  ctx.beginPath(); ctx.moveTo(box.l, box.t); ctx.lineTo(box.l, box.t + box.h); ctx.lineTo(box.l + box.w, box.t + box.h); ctx.stroke();
  ctx.fillStyle = C.comment; ctx.font = '10px ' + MONO; ctx.textAlign = 'center';
  const fx = opts.fmtX || (v => String(v)), fy = opts.fmtY || (v => String(v));
  xt.forEach(v => ctx.fillText(fx(v), xS(v), box.t + box.h + 14));
  ctx.textAlign = 'right';
  yt.forEach(v => ctx.fillText(fy(v), box.l - 5, yS(v) + 3));
  ctx.font = '11px ' + SANS; ctx.textAlign = 'center';
  if (xTitle) subText(ctx, xTitle, box.l + box.w / 2, box.t + box.h + 30);
  if (yTitle) { ctx.save(); ctx.translate(box.l - 36, box.t + box.h / 2); ctx.rotate(-Math.PI / 2); subText(ctx, yTitle, 0, 0); ctx.restore(); }
  return { xS, yS };
}

// Shade a horizontal reference range across a plot
function shadeRange(ctx, box, yS, lo, hi) {
  ctx.fillStyle = alpha(C.fg, 0.10);
  ctx.fillRect(box.l, yS(hi), box.w, yS(lo) - yS(hi));
}

// Draw a marker: filled when flagged, hollow when not, half-filled when mixed
function marker(ctx, x, y, r, col, status) {
  ctx.beginPath(); ctx.arc(x, y, r, 0, Math.PI * 2);
  if (status === 'filled') { ctx.fillStyle = col; ctx.fill(); return; }
  ctx.fillStyle = C.bgDeep; ctx.fill();
  if (status === 'half') { ctx.beginPath(); ctx.arc(x, y, r, Math.PI / 2, Math.PI * 1.5); ctx.closePath(); ctx.fillStyle = col; ctx.fill(); ctx.beginPath(); ctx.arc(x, y, r, 0, Math.PI * 2); }
  ctx.strokeStyle = col; ctx.lineWidth = 1.5; ctx.stroke(); ctx.lineWidth = 1;
}

// Show a tooltip for the nearest point {x, y, html} or containing rectangle {x, y, w, h, html}; &emsp; separates the heading from each row
function hover(canvas) {
  const tipEl = document.getElementById('tip');
  canvas.addEventListener('pointermove', ev => {
    if (!tipEl) return;
    const r = canvas.getBoundingClientRect(), k = canvas._w / r.width;
    const mx = (ev.clientX - r.left) * k, my = (ev.clientY - r.top) * k;
    let hit = null, best = 14, rectHit = null, bestArea = Infinity;
    (canvas._pts || []).forEach(p => {
      if (p.w != null && p.h != null) {
        const x0 = p.w < 0 ? p.x + p.w : p.x, x1 = x0 + Math.abs(p.w);
        const y0 = p.h < 0 ? p.y + p.h : p.y, y1 = y0 + Math.abs(p.h);
        const area = Math.abs(p.w * p.h);
        if (mx >= x0 && mx <= x1 && my >= y0 && my <= y1 && area < bestArea) { bestArea = area; rectHit = p; }
      } else {
        const d = Math.hypot(p.x - mx, p.y - my);
        if (d < best) { best = d; hit = p; }
      }
    });
    hit = hit || rectHit;
    if (!hit) { tipEl.style.opacity = 0; return; }
    const [head, ...rows] = hit.html.split(/\s*&emsp;\s*/);
    tipEl.classList.add('def');
    tipEl.innerHTML = `<div class="tip-row"><span class="tip-sym">${head}</span></div>` + rows.map(t => `<div class="tip-row">${t}</div>`).join('');
    tipEl.style.opacity = 1;
    tipEl.style.left = Math.max(8, Math.min(ev.clientX + 14, window.innerWidth - tipEl.offsetWidth - 8)) + 'px';
    tipEl.style.top = (ev.clientY - 28) + 'px';
  });
  canvas.addEventListener('pointerleave', () => { if (tipEl) tipEl.style.opacity = 0; });
}

// Register a figure: draw(ctx, W, pts, H) paints it at the canvas height attribute and pushes {x, y, html} hover points into pts
const FIGS = [];
function figure(id, draw) {
  const cv = document.getElementById(id);
  if (!cv) return;
  const H = +cv.getAttribute('height') || 280;
  FIGS.push(() => { const { ctx, W } = setup(cv, H); cv._pts = []; draw(ctx, W, cv._pts, H); });
  hover(cv);
}

// Redraw every figure on load, resize, and theme change
function drawAll() { readTokens(); FIGS.forEach(f => f()); }
let pending = false;
window.addEventListener('resize', () => { if (pending) return; pending = true; requestAnimationFrame(() => { pending = false; drawAll(); }); });
if (window.matchMedia) window.matchMedia('(prefers-color-scheme: light)').addEventListener('change', drawAll);
new MutationObserver(drawAll).observe(document.documentElement, { attributes: true, attributeFilter: ['data-theme'] });
window.addEventListener('load', drawAll);
