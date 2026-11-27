// ===== EXAMPLE FIGURES =====
// Draw from BUNDLE.example, written by run/01_example.py; replace with the page's figures

// Return a padded axis range around a list of values
function paddedRange(values, pad = 0.15) {
  const lo = Math.min(...values), hi = Math.max(...values), span = hi - lo || Math.abs(hi) || 1;
  return [lo - span * pad, hi + span * pad];
}

// Plot one point per entity, x from one summary field and y the z-score, over the shaded reference range
function entityScatter(xKey, xTitle) {
  const result = BUNDLE.example, rows = Object.entries(result.entities);
  const [rangeLo, rangeHi] = result.range;
  return (ctx, W, pts, H) => {
    const box = { l: 52, t: 12, w: W - 72, h: H - 56 };
    const zMax = Math.ceil(Math.max(rangeHi, ...rows.map(([, d]) => Math.abs(d.z))) + 0.5);
    const { xS, yS } = frame(ctx, box, paddedRange(rows.map(([, d]) => d[xKey])), [-zMax, zMax], xTitle, 'z-score');
    shadeRange(ctx, box, yS, rangeLo, rangeHi);
    rows.forEach(([key, d]) => {
      const x = xS(d[xKey]), y = yS(d.z);
      marker(ctx, x, y, 5, colorOf(key), d.inside ? 'hollow' : 'filled');

      // Tooltips render HTML, so subscripts are <sub> here and _x only in canvas text
      pts.push({ x, y, html: `${entity(key).label} &emsp; ${xTitle} ${fixed(d[xKey], 2)} &emsp; z-score ${fixed(d.z, 2)}` });
    });
  };
}
figure('fig-main', entityScatter('m', 'metric m'));
figure('fig-test-a', entityScatter('sd', 'spread s'));
