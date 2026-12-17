// ===== SYMBOL DEFINITIONS AND REFERENCE JUMPS =====
(function () {
  const tip = document.getElementById('tip');
  if (!tip) return;

  // Turn a symbol into an ASCII-safe row id
  const usedIds = new Set();
  function rowId(key) {
    let id = 'ref-' + Array.from(key).map(c => /[A-Za-z0-9]/.test(c) ? c : '-' + c.codePointAt(0).toString(36) + '-').join('').replace(/-+/g, '-').replace(/^-+|-+$/g, '');
    while (usedIds.has(id)) id += '-x';
    usedIds.add(id);
    return id;
  }

  // Collect definitions and their reference rows from the symbol table
  const DEFS = {};
  const rawSymKey = el => el.innerHTML.replace(/<sub>(.*?)<\/sub>/g, '_$1').replace(/<[^>]+>/g, '').replace(/&lt;/g, '<').replace(/&gt;/g, '>').replace(/&amp;/g, '&').trim();
  for (const tr of document.querySelectorAll('.symtable tr[data-sym]')) {
    const [sym, meaning, src, dflt] = tr.children, d = dflt ? dflt.textContent.trim() : '', keys = tr.dataset.sym.split(',');
    tr.id = rowId(keys[0]);
    const entry = { html: `<span class="tip-sym">${sym.innerHTML}</span>${src ? src.innerHTML : ''}${meaning.innerHTML}${d ? ` (default ${d})` : ''}`, row: tr };
    for (const k of keys) DEFS[k] = entry;
  }

  // Collect entity definitions from the entity table
  for (const tr of document.querySelectorAll('.entity-table tr[data-sym]')) {
    const cell = tr.children[0], keys = tr.dataset.sym.split(','), desc = cell.querySelector('.entity-desc');
    tr.id = rowId(keys[0]);
    const entry = { html: `<span class="tip-sym">${cell.querySelector('.tag').outerHTML}</span>${desc ? desc.innerHTML : ''}`, row: tr };
    for (const k of keys) DEFS[k] = entry;
  }

  // Collect equation labels and their reference rows from the equation table
  const EQS = {};
  for (const tr of document.querySelectorAll('.eqtable tr[data-eq]')) {
    tr.id = 'ref-' + tr.dataset.eq;
    EQS[tr.dataset.eq] = { html: `<span class="tip-sym">${tr.children[0].innerHTML}</span>`, row: tr };
  }

  // Match any defined key inside a formula, longest keys first
  const esc = t => t.replace(/[.*+?^${}()|[\]\\/]/g, '\\$&');
  const keys = Object.keys(DEFS).sort((a, b) => b.length - a.length).map(esc);
  const TOKENS = keys.length ? new RegExp('(?<![A-Za-z_])(?:' + keys.join('|') + ')(?![A-Za-z0-9_])', 'g') : null;
  const lookup = k => {
    const stripped = k.replace(/²/g, '');
    return DEFS[k] || DEFS[stripped] || DEFS[k.split('_')[0]] || DEFS[stripped.split('_')[0]];
  };

  // Skip substring matching on non-equation code that looks like paths, CLI flags, quotes, or bracketed literals
  const NON_MATH = /(?:[^\s]\/[^\s]|--|["'[\]]|^\s*-[A-Za-z]\s)/;

  // List the definitions for a name, a symbol, or a formula, with a formula's equation first
  function defsFor(el) {
    if (el.classList.contains('no-def')) return [];
    if (el.classList.contains('sym')) {
      const d = lookup(el.dataset.key);
      return d ? [d] : [];
    }
    if (el.classList.contains('tag')) {
      const s = el.textContent.trim();
      return DEFS[s] ? [DEFS[s]] : [];
    }
    const raw = rawSymKey(el), stripped = raw.replace(/²/g, '');
    if (!el.dataset.eq) {
      if (DEFS[raw]) return [DEFS[raw]];
      if (DEFS[stripped]) return [DEFS[stripped]];
      if (NON_MATH.test(raw)) return [];
    }
    const eq = el.dataset.eq && EQS[el.dataset.eq] ? [EQS[el.dataset.eq]] : [];
    const rawFound = TOKENS ? (raw.match(TOKENS) || []).map(lookup).filter(Boolean) : [];
    const rest = TOKENS ? raw.replace(TOKENS, ' ').replace(/²/g, '') : '';
    const strippedFound = TOKENS && stripped !== raw ? (rest.match(TOKENS) || []).map(lookup).filter(Boolean) : [];
    return [...eq, ...new Set([...rawFound, ...strippedFound])];
  }
  function defTarget(node) {
    const el = node && node.closest && node.closest('code, .tag, .eqtable .sym');
    if (!el || el.classList.contains('no-def') || el.closest('.symtable td:first-child, .entity-table td:first-child, .tooltip, .no-def')) return null;
    return defsFor(el).length ? el : null;
  }

  // Mark defined names and symbols, including ones the figures add later
  function markDefs(root) {
    if (defTarget(root)) root.classList.add('has-def');
    for (const el of root.querySelectorAll('code, .tag, .eqtable .sym')) if (defTarget(el)) el.classList.add('has-def');
  }
  markDefs(document.body);
  new MutationObserver(muts => {
    for (const m of muts) for (const n of m.addedNodes) if (n.nodeType === 1 && !n.closest('.tooltip')) markDefs(n);
  }).observe(document.body, { childList: true, subtree: true });

  // Show definitions below a name or symbol, with a hint that a click opens the reference
  let defEl = null, lastPointer = 'mouse';
  function showDef(el) {
    defEl = el;
    const hint = `<div class="tip-hint">${lastPointer === 'touch' ? 'Tap again' : 'Click'} for the full reference</div>`;
    tip.classList.add('def');
    tip.innerHTML = defsFor(el).map(d => `<div class="tip-row">${d.html}</div>`).join('') + hint;
    tip.style.opacity = 1;
    const r = el.getBoundingClientRect(), tw = tip.offsetWidth, th = tip.offsetHeight;
    tip.style.left = Math.max(8, Math.min(r.left, window.innerWidth - tw - 8)) + 'px';
    tip.style.top = (r.bottom + 6 + th > window.innerHeight ? r.top - th - 6 : r.bottom + 6) + 'px';
  }
  function hideDef() {
    if (!defEl) return;
    defEl = null; tip.style.opacity = 0;
  }

  // Scroll to a reference row and highlight it briefly
  const reduceMotion = window.matchMedia ? window.matchMedia('(prefers-reduced-motion: reduce)').matches : false;
  function jumpTo(row) {
    try {
      history.pushState(null, '', '#' + row.id);
    } catch (err) {
      // Sandboxed frames can refuse history changes; scrolling still works
    }
    row.scrollIntoView({ block: 'center', behavior: reduceMotion ? 'auto' : 'smooth' });
    row.classList.remove('flash'); void row.offsetWidth; row.classList.add('flash');
    setTimeout(() => row.classList.remove('flash'), 1800);
  }

  // Show definitions on hover and on a first tap; jump to the reference on click or a second tap
  document.addEventListener('pointerdown', e => { lastPointer = e.pointerType || 'mouse'; }, true);
  document.addEventListener('pointerover', e => {
    if (e.pointerType === 'touch') return;
    const el = defTarget(e.target);
    if (el) showDef(el);
  });
  document.addEventListener('pointerout', e => {
    if (e.pointerType !== 'touch' && defEl && !defEl.contains(e.relatedTarget)) hideDef();
  });
  document.addEventListener('click', e => {
    const el = defTarget(e.target);
    if (!el) { hideDef(); return; }
    if (lastPointer === 'touch' && el !== defEl) { showDef(el); return; }
    hideDef();
    jumpTo(defsFor(el)[0].row);
  });
  window.addEventListener('scroll', hideDef, { passive: true });
})();
