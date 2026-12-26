/* RDNA4 Lab's reference tools and activity monitor. One persistent view per tool keeps
 * filters, configuration drafts and keyboard focus intact across controller refreshes. */
export function createTools(host, {demo, standalone, baseURL, openModel}) {
  const root = host.attachShadow({mode:'open'});
  const managed = !standalone;
  const DATA_URL = './data/recipes.json';
  const embedded = document.getElementById('recipe-data');
  const panels = ['picker','benchmarks','setup','troubleshoot','live'];
  root.innerHTML = `
    <div id="load-state" role="status">Loading…</div>
    ${panels.map(id => `<section id="view-${id}" hidden></section>`).join('')}
    <div id="footer" class="foot" hidden></div>
    <div id="tooltip" class="tooltip" hidden></div><div id="toast" class="toast" role="status"></div>`;
  const style = document.getElementById('tool-style');
  if (style) root.append(style.content.cloneNode(true));
  else {
    const sheet = document.createElement('link');
    sheet.rel = 'stylesheet';
    sheet.href = './styles.css';
    root.prepend(sheet);
  }
  const LS_FILTERS = managed ? 'rdna4-lab:recipes:v1' : 'exl3-rdna4:picker-filters:v2';


  // Series colours resolve through CSS custom properties so both themes share one render.
  const C = { s1: 'var(--c1)', s2: 'var(--c2)', s3: 'var(--c3)' };

  const state = {
    data: null,
    view: null,
    filters: null,
    selectedId: null,
    heroId: null,
    benchTab: 'comparison',
    fixGroup: null,
    fixQuery: '',
    rankBy: 'code',
    fixOpen: new Set(),
  };

  const charts = new Map(); // slot id -> (width) => svg string
  const $ = (sel, scope = root) => scope.querySelector(sel);
  const $$ = (sel, scope = root) => Array.from(scope.querySelectorAll(sel));


  // ── Formatting ────────────────────────────────────────────────────────────
  const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));

  /** Format a number keeping exactly the precision present in the value. */
  function fmt(n) {
    if (n === null || n === undefined || n === '') return '—';
    if (typeof n !== 'number') return String(n);
    const s = String(n);
    const dec = s.includes('.') ? s.split('.')[1].length : 0;
    return n.toLocaleString('en-US', { minimumFractionDigits: dec, maximumFractionDigits: dec });
  }
  const fmtGB = (v) => Number(v).toFixed(1);
  const fmtFixed = (n, d) => Number(n).toLocaleString('en-US', { minimumFractionDigits: d, maximumFractionDigits: d });

  // Literal precision from the JSON source text (e.g. "213.0" stays "213.0").
  const PREC = new WeakMap();
  function parseWithPrecision(text) {
    return JSON.parse(text, function reviver(key, value, ctx) {
      if (typeof value === 'number' && ctx && typeof ctx.source === 'string') {
        const m = ctx.source.match(/\.(\d+)/);
        if (m) {
          const rec = PREC.get(this) || {};
          rec[key] = m[1].length;
          PREC.set(this, rec);
        }
      }
      return value;
    });
  }
  /** Format obj[key] with the exact number of decimals written in recipes.json. */
  function fv(obj, key) {
    const n = obj ? obj[key] : null;
    if (typeof n !== 'number') return fmt(n);
    const rec = PREC.get(obj);
    return rec && rec[key] != null ? fmtFixed(n, rec[key]) : fmt(n);
  }
  const col = (rows, key) => ({ values: rows.map((r) => r[key]), labels: rows.map((r) => fv(r, key)) });
  const signed = (v, d = 1) => `${v >= 0 ? '+' : '−'}${fmtFixed(Math.abs(v), d)}`;
  const uniqSorted = (arr) => Array.from(new Set(arr)).sort((a, b) => a - b);
  const inlineCode = (s) => esc(s).replace(/`([^`]+)`/g, '<code>$1</code>');

  /** "Qwen4-35B-A3B · 256k Daily Driver" → ["Qwen4-35B-A3B", "256k Daily Driver"] */
  function splitName(name) {
    const i = String(name).indexOf(' · ');
    return i < 0 ? [String(name), ''] : [name.slice(0, i), name.slice(i + 3)];
  }

  /**
   * Split a measured string field into its leading figure and the verbatim remainder,
   * so provenance (commits, depth, harness) moves into a caption instead of the big number.
   * "2,953–2,968 @ 64k–128k (40631551)" → { big: "2,953–2,968", rest: "@ 64k–128k (40631551)" }
   */
  function splitMetric(v) {
    if (typeof v === 'number') return { big: fmt(v), rest: '' };
    const s = String(v ?? '').trim();
    const m = s.match(/^(\d[\d,.]*(?:\s*[–-]\s*\d[\d,.]*)?)(?:\s+(.*))?$/);
    if (!m) return { big: null, rest: s };
    let rest = (m[2] || '').trim();
    if (/^\([^()]*\)$/.test(rest)) rest = rest.slice(1, -1);
    else if (rest && !rest.startsWith('@')) rest = s; // compound value ("a (x) / b (y)"): keep the field verbatim
    if (/^[0-9a-f]{7,8}$/.test(rest)) rest = `on ${rest}`;
    return { big: m[1].replace(/\s*[–-]\s*/, '–'), rest };
  }

  function storageGet(key, fallback) {
    try { const v = localStorage.getItem(key); return v ? JSON.parse(v) : fallback; } catch { return fallback; }
  }
  function storageSet(key, value) {
    try { localStorage.setItem(key, JSON.stringify(value)); } catch { /* private mode / file:// */ }
  }

  const sourceLine = (src) => `<p class="source"><span class="source__k">Source</span><code>${esc(src)}</code></p>`;

  // ── Clipboard ─────────────────────────────────────────────────────────────
  async function copyText(text) {
    if (navigator.clipboard && window.isSecureContext) {
      try { await navigator.clipboard.writeText(text); return true; } catch { /* fall through */ }
    }
    const ta = document.createElement('textarea');
    ta.value = text;
    ta.setAttribute('readonly', '');
    ta.style.cssText = 'position:fixed;top:0;left:0;width:1px;height:1px;opacity:0;pointer-events:none;';
    document.body.appendChild(ta);
    const prevFocus = root.activeElement;
    ta.focus();
    ta.select();
    ta.setSelectionRange(0, text.length);
    let ok = false;
    try { ok = document.execCommand('copy'); } catch { ok = false; }
    ta.remove();
    if (prevFocus && prevFocus.focus) prevFocus.focus({ preventScroll: true });
    return ok;
  }

  const COPY_ICON = '<svg width="11" height="11" viewBox="0 0 12 12" aria-hidden="true"><rect x="3.5" y="3.5" width="7" height="7" fill="none" stroke="currentColor" stroke-width="1.2"/><path d="M8.5 1.5h-7v7" fill="none" stroke="currentColor" stroke-width="1.2"/></svg>';
  const copyBtn = (text, label = 'Copy') =>
    `<button type="button" class="cmd__copy" data-copy="${esc(text)}" aria-label="${esc(label)}: ${esc(text)}">${COPY_ICON}<span>Copy</span></button>`;

  const cmdInline = (cmd) => `<div class="cmd cmd--inline"><pre class="cmd__line"><span class="cmd__prompt" aria-hidden="true">$</span><code>${esc(cmd)}</code></pre>${copyBtn(cmd, 'Copy command')}</div>`;

  function toast(msg) {
    const t = $('#toast');
    t.textContent = msg;
    t.classList.add('is-on');
    clearTimeout(toast._t);
    toast._t = setTimeout(() => t.classList.remove('is-on'), 1600);
  }

  root.addEventListener('click', async (e) => {
    const btn = e.target.closest('[data-copy]');
    if (!btn) return;
    const text = btn.getAttribute('data-copy');
    const ok = await copyText(text);
    const span = btn.querySelector('span');
    if (ok) {
      btn.classList.add('is-copied');
      if (span) span.textContent = 'Copied';
      toast('Copied to clipboard');
    } else {
      if (span) span.textContent = 'Ctrl+C';
      toast('Clipboard blocked — select and copy manually');
    }
    clearTimeout(btn._t);
    btn._t = setTimeout(() => { btn.classList.remove('is-copied'); if (span) span.textContent = 'Copy'; }, 1600);
  });

  // ── Tooltip ───────────────────────────────────────────────────────────────
  const tip = () => $('#tooltip');
  function showTip(html, x, y) {
    const t = tip();
    t.innerHTML = html;
    t.hidden = false;
    const r = t.getBoundingClientRect();
    let left = x + 14;
    let top = y + 14;
    if (left + r.width > window.innerWidth - 8) left = x - r.width - 14;
    if (top + r.height > window.innerHeight - 8) top = y - r.height - 14;
    t.style.left = `${Math.max(8, left)}px`;
    t.style.top = `${Math.max(8, top)}px`;
  }
  const hideTip = () => { tip().hidden = true; };
  root.addEventListener('pointermove', (e) => {
    const el = e.target.closest && e.target.closest('[data-tip]');
    if (el) showTip(el.getAttribute('data-tip'), e.clientX, e.clientY); else hideTip();
  });
  root.addEventListener('focusin', (e) => {
    const el = e.target.closest && e.target.closest('[data-tip]');
    if (!el) { hideTip(); return; }
    const r = el.getBoundingClientRect();
    showTip(el.getAttribute('data-tip'), r.left + r.width / 2, r.top + 8);
  });
  root.addEventListener('focusout', hideTip);
  host.parentElement.addEventListener('scroll', hideTip, { passive: true });
  root.addEventListener('pointerleave', hideTip);
  root.addEventListener('submit', e => e.preventDefault());

  const ttRow = (color, name, value) =>
    `<div class="tt-row"><span>${color ? `<i class="tt-sw" style="background:${color}"></i>` : ''}${esc(name)}</span><b>${esc(value)}</b></div>`;
  const ttTitle = (label, sub) => `<div class="tt-title">${esc(label)}${sub ? ` <span class="tt-sub">· ${esc([].concat(sub).join(' · '))}</span>` : ''}</div>`;

  // ── SVG chart primitives ─────────────────────────────────────────────────
  function niceTicks(max, target = 5) {
    if (!(max > 0)) return { top: 1, step: 1, ticks: [0, 1] };
    const raw = max / target;
    const mag = 10 ** Math.floor(Math.log10(raw));
    const n = raw / mag;
    const step = (n <= 1 ? 1 : n <= 2 ? 2 : n <= 2.5 ? 2.5 : n <= 5 ? 5 : 10) * mag;
    const top = Math.ceil(max / step) * step;
    const ticks = [];
    for (let v = 0; v <= top + step / 2; v += step) ticks.push(+v.toFixed(6));
    return { top, step, ticks };
  }
  const tickFmt = (v) => (Math.abs(v) >= 1000 ? Math.round(v).toLocaleString('en-US') : String(+v.toFixed(2)));
  const textW = (s, px = 11) => String(s).length * px * 0.6;
  const subLines = (c) => (c.sub == null ? [] : [].concat(c.sub));

  /** Vertical bar, square-shouldered (1px radius) and anchored to baseline. */
  function barPath(x, y, w, h) {
    if (h <= 0) return '';
    const r = Math.min(1, w / 2, h);
    return `M${x},${y + h}V${y + r}Q${x},${y} ${x + r},${y}H${x + w - r}Q${x + w},${y} ${x + w},${y + r}V${y + h}Z`;
  }

  function hatch(id, color) {
    return `<pattern id="${id}" width="5" height="5" patternUnits="userSpaceOnUse" patternTransform="rotate(45)"><rect width="5" height="5" style="fill:${color}" opacity=".18"/><rect width="1.6" height="5" style="fill:${color}"/></pattern>`;
  }

  function svgGrid(m, pw, ticks, y, unit) {
    let g = '';
    ticks.forEach((t) => {
      g += `<line class="grid" x1="${m.l}" x2="${m.l + pw}" y1="${y(t)}" y2="${y(t)}"/>`;
      g += `<text class="tick" x="${m.l - 8}" y="${y(t) + 3.5}" text-anchor="end">${tickFmt(t)}</text>`;
    });
    if (unit) g += `<text class="tick" x="${m.l - 8}" y="${m.t - 12}" text-anchor="end">${esc(unit)}</text>`;
    return g;
  }

  /**
   * Grouped vertical bar chart.
   * spec: { id, categories:[{label, sub}], series:[{name,color,values,labels,texture}], unit, unitShort, height, refLine:{value,label}, extraTip }
   */
  function barChart(spec, W) {
    const H = spec.height || 260;
    const maxSub = Math.max(0, ...spec.categories.map((c) => subLines(c).length));
    const m = { l: 48, r: 8, t: 24, b: 30 + maxSub * 13 };
    const pw = Math.max(80, W - m.l - m.r);
    const ph = H - m.t - m.b;
    const all = spec.series.flatMap((s) => s.values).filter((v) => typeof v === 'number');
    const maxV = Math.max(...all, spec.refLine ? spec.refLine.value : 0, spec.yMax || 0);
    const { top, ticks } = niceTicks(maxV);
    const y = (v) => m.t + ph - (v / top) * ph;
    const nC = spec.categories.length;
    const nS = spec.series.length;
    const gw = pw / nC;
    const gap = 3;
    const bw = Math.min(40, (gw * 0.7 - gap * (nS - 1)) / nS);
    const groupW = bw * nS + gap * (nS - 1);
    const lab = (s, i) => esc(s.labels ? s.labels[i] : fmt(s.values[i]));
    const fits = (px) => spec.series.every((s) => s.values.every((v, i) => v == null || textW(lab(s, i), px) <= bw + gap));
    const labelPx = fits(12) ? 12 : fits(11) ? 11 : 0;

    let g = svgGrid(m, pw, ticks, y, spec.unit);

    let defs = '';
    spec.series.forEach((s, si) => { if (s.texture) defs += hatch(`tx-${spec.id}-${si}`, s.color); });

    let bars = '';
    let hits = '';
    spec.categories.forEach((c, ci) => {
      const gx = m.l + gw * ci + (gw - groupW) / 2;
      let tt = ttTitle(c.label, c.sub);
      const said = [];
      spec.series.forEach((s, si) => {
        const v = s.values[ci];
        const x = gx + si * (bw + gap);
        const val = v == null ? 'not measured' : `${s.labels ? s.labels[ci] : fmt(v)}${spec.unitShort ? ` ${spec.unitShort}` : ''}`;
        said.push(`${s.name}: ${val}`);
        tt += ttRow(s.color, s.tip || s.name, v == null ? 'not measured' : `${lab(s, ci)}${spec.unitShort ? ` ${spec.unitShort}` : ''}`);
        if (v == null) {
          bars += `<line x1="${x + 2}" x2="${x + bw - 2}" y1="${m.t + ph - 0.5}" y2="${m.t + ph - 0.5}" style="stroke:var(--ctl)" stroke-dasharray="2 2"/>`;
          if (bw >= 20) bars += `<text class="tick" x="${x + bw / 2}" y="${m.t + ph - 6}" text-anchor="middle" style="font-size:10px;fill:var(--fg-2)">n/a</text>`;
          return;
        }
        const fill = s.texture ? `url(#tx-${spec.id}-${si})` : s.color;
        bars += `<path class="mark" d="${barPath(x, y(v), bw, m.t + ph - y(v))}" style="fill:${fill}${s.texture ? `;stroke:${s.color}` : ''}"${s.texture ? ' stroke-width="1"' : ''}/>`;
        if (labelPx) bars += `<text class="vlabel" x="${x + bw / 2}" y="${y(v) - 5}" text-anchor="middle" style="font-size:${labelPx}px">${lab(s, ci)}</text>`;
      });
      if (spec.extraTip) tt += spec.extraTip(ci);
      const cx = m.l + gw * ci + gw / 2;
      g += `<text class="xlabel" x="${cx}" y="${m.t + ph + 17}" text-anchor="middle">${esc(c.label)}</text>`;
      (gw < 96 && c.subShort ? [].concat(c.subShort) : subLines(c)).forEach((line, li) => { g += `<text class="tick" x="${cx}" y="${m.t + ph + 31 + li * 13}" text-anchor="middle">${esc(line)}</text>`; });
      hits += `<rect class="hit" x="${m.l + gw * ci + 1}" y="${m.t - 10}" width="${gw - 2}" height="${ph + 10}" tabindex="0" role="img" aria-label="${esc(`${c.label} — ${said.join('; ')}`)}" data-tip="${esc(tt)}"/>`;
    });

    let ref = '';
    if (spec.refLine) {
      const ry = y(spec.refLine.value);
      ref = `<line x1="${m.l}" x2="${m.l + pw}" y1="${ry}" y2="${ry}" style="stroke:var(--accent)" stroke-width="1" stroke-dasharray="4 3"/>` +
        `<text class="reflabel" x="${m.l + 4}" y="${ry - 6}" text-anchor="start">${esc(spec.refLine.label)}</text>`;
    }
    const axis = `<line class="axis" x1="${m.l}" x2="${m.l + pw}" y1="${m.t + ph}" y2="${m.t + ph}"/>`;
    return `<svg class="chart" viewBox="0 0 ${W} ${H}" width="${W}" height="${H}" role="group" aria-label="${esc(spec.aria || '')}"><defs>${defs}</defs>${g}${ref}${bars}${axis}${hits}</svg>`;
  }

  /**
   * Multi-series line chart over categorical x with crosshair + tooltip and direct end labels.
   * spec: { categories:[{label,sub}], series:[{name,short,color,values,labels,dash}], unit, unitShort, height }
   */
  function lineChart(spec, W) {
    const H = spec.height || 280;
    const wide = W >= 520;
    const endLabelW = Math.min(110, Math.max(...spec.series.map((s) => Math.max(textW(s.short || s.name, 10), textW(s.labels ? s.labels[s.labels.length - 1] : '', 10.5)))) + 18);
    const showSubs = W >= 440;
    const maxSub = showSubs ? Math.max(0, ...spec.categories.map((c) => subLines(c).length)) : 0;
    const m = { l: 48, r: wide ? endLabelW : 14, t: 24, b: 30 + maxSub * 13 };
    const pw = Math.max(80, W - m.l - m.r);
    const ph = H - m.t - m.b;
    const all = spec.series.flatMap((s) => s.values).filter((v) => typeof v === 'number');
    const { top, ticks } = niceTicks(Math.max(...all));
    const y = (v) => m.t + ph - (v / top) * ph;
    const nC = spec.categories.length;
    const pad = Math.min(44, (pw / Math.max(1, nC - 1)) * 0.22);
    const x = (i) => m.l + pad + (nC === 1 ? 0 : ((pw - 2 * pad) / (nC - 1)) * i);

    let g = svgGrid(m, pw, ticks, y, spec.unit);
    spec.categories.forEach((c, i) => {
      g += `<text class="xlabel" x="${x(i)}" y="${m.t + ph + 17}" text-anchor="middle">${esc(c.label)}</text>`;
      if (showSubs) subLines(c).forEach((line, li) => { g += `<text class="tick" x="${x(i)}" y="${m.t + ph + 31 + li * 13}" text-anchor="middle">${esc(line)}</text>`; });
    });

    let lines = '';
    const ends = [];
    spec.series.forEach((s) => {
      let d = '';
      let pen = false;
      s.values.forEach((v, i) => {
        if (v == null) { pen = false; return; }
        d += `${pen ? 'L' : 'M'}${x(i)},${y(v)}`;
        pen = true;
      });
      lines += `<path class="mark" d="${d}" fill="none" style="stroke:${s.color}" stroke-width="1.75" stroke-linejoin="round"${s.dash ? ' stroke-dasharray="5 4"' : ''}/>`;
      s.values.forEach((v, i) => {
        if (v == null) return;
        lines += `<rect class="mark" x="${x(i) - 3.5}" y="${y(v) - 3.5}" width="7" height="7" style="fill:${s.color};stroke:var(--bg)" stroke-width="2" paint-order="stroke"/>`;
      });
      const li = s.values.map((v, i) => (v == null ? -1 : i)).filter((i) => i >= 0).pop();
      if (li !== undefined) ends.push({ y: y(s.values[li]), x: x(li), s, label: s.labels ? s.labels[li] : fmt(s.values[li]) });
    });
    if (wide) {
      ends.sort((a, b) => a.y - b.y);
      for (let i = 1; i < ends.length; i++) if (ends[i].y - ends[i - 1].y < 26) ends[i].y = ends[i - 1].y + 26;
      ends.forEach((e) => {
        lines += `<text class="vlabel" x="${e.x + 12}" y="${e.y + 1}">${esc(e.label)}</text>`;
        lines += `<text class="tick" x="${e.x + 12}" y="${e.y + 13}">${esc(e.s.short || e.s.name)}</text>`;
      });
    } else {
      // Narrow charts: labels sit above their points; push apart any that would overlap.
      ends.sort((a, b) => a.y - b.y);
      for (let i = 1; i < ends.length; i++) if (ends[i].y - ends[i - 1].y < 15) ends[i].y = ends[i - 1].y + 15;
      ends.forEach((e) => { lines += `<text class="vlabel vlabel--muted" x="${e.x}" y="${e.y - 10}" text-anchor="end">${esc(e.label)}</text>`; });
    }
    if (spec.labelFirst) {
      const firsts = spec.series.map((s) => ({ v: s.values[0], s })).filter((f) => f.v != null).map((f) => ({ y: y(f.v), label: f.s.labels ? f.s.labels[0] : fmt(f.v) })).sort((a, b) => a.y - b.y);
      for (let i = 1; i < firsts.length; i++) if (firsts[i].y - firsts[i - 1].y < 15) firsts[i].y = firsts[i - 1].y + 15;
      firsts.forEach((f) => { lines += `<text class="vlabel vlabel--muted" x="${x(0) - 4}" y="${f.y - 10}" text-anchor="start">${esc(f.label)}</text>`; });
    }

    let hits = '';
    spec.categories.forEach((c, i) => {
      const x0 = i === 0 ? m.l : (x(i - 1) + x(i)) / 2;
      const x1 = i === nC - 1 ? m.l + pw : (x(i) + x(i + 1)) / 2;
      let tt = ttTitle(c.label, c.sub);
      const said = spec.series.map((s) => `${s.name}: ${s.values[i] == null ? 'not measured' : `${s.labels ? s.labels[i] : fmt(s.values[i])}${spec.unitShort ? ` ${spec.unitShort}` : ''}`}`);
      spec.series.forEach((s) => { tt += ttRow(s.color, s.tip || s.name, s.values[i] == null ? 'not measured' : `${s.labels ? s.labels[i] : fmt(s.values[i])}${spec.unitShort ? ` ${spec.unitShort}` : ''}`); });
      if (spec.extraTip) tt += spec.extraTip(i);
      hits += `<g class="hitcol"><line class="crosshair" x1="${x(i)}" x2="${x(i)}" y1="${m.t}" y2="${m.t + ph}"/><rect class="hit" x="${x0}" y="${m.t - 10}" width="${Math.max(1, x1 - x0)}" height="${ph + 10}" tabindex="0" role="img" aria-label="${esc(`${c.label} — ${said.join('; ')}`)}" data-tip="${esc(tt)}"/></g>`;
    });
    const axis = `<line class="axis" x1="${m.l}" x2="${m.l + pw}" y1="${m.t + ph}" y2="${m.t + ph}"/>`;
    return `<svg class="chart" viewBox="0 0 ${W} ${H}" width="${W}" height="${H}" role="group" aria-label="${esc(spec.aria || '')}">${g}${axis}${lines}${hits}</svg>`;
  }

  function legend(series, box = false) {
    return `<div class="legend">${series.map((s) => {
      let bg = `background:${s.color}`;
      if (s.dash && !box) bg = `background:repeating-linear-gradient(90deg,${s.color} 0 5px,transparent 5px 8px)`;
      if (s.texture) bg = `background:repeating-linear-gradient(135deg,${s.color} 0 1.5px,transparent 1.5px 3.5px);box-shadow:inset 0 0 0 1px ${s.color}`;
      return `<span class="legend__item"><i class="legend__sw ${box ? 'legend__sw--box' : ''}" style="${bg}"></i>${esc(s.name)}</span>`;
    }).join('')}</div>`;
  }

  /** Register a chart for a slot; it is (re)drawn at the slot's actual pixel width. */
  function chartSlot(id, render) {
    charts.set(id, render);
    return `<div class="chart-slot" data-chart="${id}"></div>`;
  }
  function drawCharts(scope = root) {
    $$('.chart-slot', scope).forEach((slot) => {
      const fn = charts.get(slot.dataset.chart);
      if (!fn) return;
      const w = Math.max(260, Math.floor(slot.clientWidth));
      if (slot._w === w) return;
      slot._w = w;
      slot.innerHTML = fn(w);
    });
  }
  function hbarGroup(bars, max) {
    const solo = bars.length === 1;
    return `<div class="hb${solo ? ' hb--solo' : ''}">${bars.map((b) => {
      const w = max > 0 && typeof b.value === 'number' ? Math.max(0, (b.value / max) * 100) : 0;
      return `<div class="hb__row ${b.win ? 'is-win' : ''}" data-tip="${esc(ttRow(b.color, b.name, b.display))}">
        <span class="hb__name" title="${esc(b.name)}">${esc(b.short || b.name)}</span>
        <span class="hb__track"><span class="hb__fill" style="width:${w}%;background:${b.fill || b.color}"></span></span>
        <span class="hb__val">${esc(b.display)}</span>
      </div>`;
    }).join('')}</div>`;
  }

  function dataTable(cols, rows, open = false) {
    const head = cols.map((c) => `<th class="${c.txt ? 'txt' : ''}" scope="col">${esc(c.label)}</th>`).join('');
    const body = rows.map((r) => `<tr>${cols.map((c, i) => {
      const raw = typeof c.get === 'function' ? c.get(r) : r[c.key];
      const cls = [c.txt ? 'txt' : '', raw == null ? 'null' : '', c.cls ? c.cls(r) : ''].join(' ').trim();
      const val = c.render ? c.render(raw, r) : esc(c.key ? fv(r, c.key) : fmt(raw));
      return i === 0 ? `<th scope="row" class="${cls}">${val}</th>` : `<td class="${cls}">${val}</td>`;
    }).join('')}</tr>`).join('');
    return `<details class="data"${open ? ' open' : ''}><summary><span class="label">Data table</span><span class="data__n">${rows.length} rows · exact values from recipes.json</span></summary><div class="data__scroll"><table class="dtable"><thead><tr>${head}</tr></thead><tbody>${body}</tbody></table></div></details>`;
  }

  // ── Derived hardware facts (parsed from data.hardware strings) ───────────
  function cardLimitMiB(d) {
    const m = String(d.hardware.gpu || '').match(/([\d,]+)\s*MiB/);
    return m ? Number(m[1].replace(/,/g, '')) : null;
  }
  function gpuBadge(d) {
    const g = String(d.hardware.gpu || '');
    const name = g.split('(')[0].replace(/^AMD\s+Radeon\s+/i, '').trim();
    const gb = (g.match(/(\d+)\s*GB/) || [])[1];
    const arch = (g.match(/gfx\d+/) || [])[0];
    return { name, gb, arch };
  }

  // ── Chrome ────────────────────────────────────────────────────────────────
  function renderChrome(d) {
    const m = d.meta;
    const hwLabels = { gpu: 'GPU', cpu: 'CPU', ram: 'Memory', storage: 'Storage', os: 'System' };
    const build = [
      ['ExLlamaV3', `${m.exllamav3_short} (${m.exllamav3_version})`, m.exllamav3_commit],
      ['TabbyAPI', m.tabby_short, m.tabby_commit],
      ['Patch stack', `${fmt(m.patch_commit_count)} commits`],
      ['Dataset updated', m.updated_date],
    ];
    $('#footer').innerHTML = `<div class="wrap foot__row">
      <p class="foot__pin">EXL3 profiles use ExLlamaV3 <code>${esc(m.exllamav3_short)}</code> and TabbyAPI <code>${esc(m.tabby_short)}</code>, ${esc(gpuBadge(d).name)}</p>
      <details class="foot__d"><summary>Reference rig and sources</summary>
        <div class="foot__grid">
          <table class="kv-table"><tbody>${Object.entries(d.hardware).map(([k, v]) => `<tr><th scope="row">${esc(hwLabels[k] || k)}</th><td>${esc(v)}</td></tr>`).join('')}</tbody></table>
          <table class="kv-table"><tbody>${build.map(([k, v, t]) => `<tr><th scope="row">${esc(k)}</th><td${t ? ` title="${esc(t)}"` : ''}>${esc(v)}</td></tr>`).join('')}</tbody></table>
        </div>
        <p class="foot__note">${esc(m.note)} <a href="${DATA_URL}">Download the dataset</a></p>
      </details>
    </div>`;
  }

  /** Tables that scroll sideways get a fade on the edge that still has content. */
  function markScrollers() {
    $$('.tbl-wrap').forEach((w) => {
      const more = w.scrollWidth > w.clientWidth + 2 && w.scrollLeft + w.clientWidth < w.scrollWidth - 2;
      w.classList.toggle('is-scroll', more);
      if (!w._sc) { w._sc = true; w.addEventListener('scroll', () => markScrollers(), { passive: true }); }
    });
  }
  window.addEventListener('resize', () => requestAnimationFrame(markScrollers));

  const WORKLOAD_LABELS = { coding: 'Coding', agents: 'Agents', prose: 'Prose', vision: 'Vision' };
  // Install and container both run container/run.sh: no API key, localhost only. Host installs use a key.
  const MODE_LABELS = {
    install: { label: 'Install and start', auth: 'none', note: 'Installs the recipe and starts the container. No API key; listens on 127.0.0.1:8096.' },
    container: { label: 'Container', auth: 'none', note: 'Starts the container from a checkout. No API key; listens on 127.0.0.1:8096.' },
    host: { label: 'Host install', auth: 'env', note: 'Runs TabbyAPI from a host install. Needs the API key from tabbyAPI/api_tokens.yml.' },
  };
  const CTX_BUCKETS = [
    { value: 'any', label: 'Any', lo: 0, hi: Infinity },
    { value: '64-96k', label: '64–96k', lo: 65536, hi: 98304 },
    { value: '128k', label: '128k', lo: 98305, hi: 131072 },
    { value: '256k', label: '256k', lo: 131073, hi: 262144 },
    { value: '512k', label: '512k', lo: 262145, hi: 524288 },
    { value: '1m', label: '1M', lo: 524289, hi: Infinity },
  ];

  const isRadiance = (p) => servingFamilies()[p?.family]?.backend === 'radiance';

  function filterDefs(d) {
    const P = d.profiles;
    const desk = uniqSorted(P.map((p) => p.max_desktop_vram_gb));
    const deskNames = (i, n) => (i === 0 ? 'Free card' : i === n - 1 ? 'Heavy' : 'Light');
    const ram = uniqSorted(P.map((p) => p.min_ram_gb));
    const wl = [];
    P.forEach((p) => p.workloads.forEach((w) => { if (!wl.includes(w)) wl.push(w); }));
    return [
      { key: 'desktop', legend: 'Desktop on the GPU', options: desk.map((v, i) => ({ value: String(v), label: deskNames(i, desk.length), sub: `${i === 0 ? '≤' : '~'}${fmtGB(v)} GB` })) },
      { key: 'ram', legend: 'System RAM', options: ram.map((v, i) => ({ value: String(v), label: `${v} GB${i === ram.length - 1 ? '+' : ''}` })) },
      { key: 'ctx', legend: 'Context', options: CTX_BUCKETS.map((b) => ({ value: b.value, label: b.label })) },
      { key: 'workload', legend: 'Workload', options: [{ value: 'any', label: 'Any' }, ...wl.map((w) => ({ value: w, label: WORKLOAD_LABELS[w] || w }))] },
    ];
  }

  function defaultFilters(defs, d) {
    const desk = defs.find((f) => f.key === 'desktop').options;
    const ram = defs.find((f) => f.key === 'ram').options;
    return {
      desktop: desk[session.mode === 'full_gpu' ? 0 : Math.min(1, desk.length - 1)].value,
      ram: (ram.find(o => Number(o.value) === session.system?.ram.class_gb) || ram[ram.length - 1]).value,
      ctx: 'any',
      workload: 'any',
      mode: Object.keys(d.profiles[0].commands)[0],
    };
  }

  function ctxFlag(p) {
    const m = (p.commands.container || '').match(/CTX=(\S+)/) || (p.commands.install || '').match(/CTX=(\S+)/);
    return m ? m[1] : null;
  }

  /** Each unmet choice, with the option value that would make the profile fit. */
  function misses(p, f, defs) {
    const out = [];
    const opts = (k) => defs.find((x) => x.key === k).options.map((o) => o.value);
    if (Number(f.desktop) > p.max_desktop_vram_gb + 1e-9) {
      const ok = opts('desktop').filter((v) => Number(v) <= p.max_desktop_vram_gb + 1e-9);
      out.push({ key: 'desktop', why: `needs ≤${fmtGB(p.max_desktop_vram_gb)} GB desktop`, to: ok[ok.length - 1] });
    }
    if (Number(f.ram) < p.min_ram_gb) {
      out.push({ key: 'ram', why: `needs ${p.min_ram_gb} GB RAM`, to: opts('ram').find((v) => Number(v) >= p.min_ram_gb) });
    }
    const b = CTX_BUCKETS.find((x) => x.value === f.ctx);
    if (b && b.value !== 'any' && !(p.context_tokens >= b.lo && p.context_tokens <= b.hi)) {
      out.push({ key: 'ctx', why: `context is ${p.context_label}`, to: (CTX_BUCKETS.find((x) => x.value !== 'any' && p.context_tokens >= x.lo && p.context_tokens <= x.hi) || {}).value || 'any' });
    }
    if (f.workload !== 'any' && !p.workloads.includes(f.workload)) {
      const flag = ctxFlag(p);
      out.push({ key: 'workload', why: f.workload === 'vision' && p.vision === false ? (flag ? `no vision at CTX=${flag}` : 'no vision') : `not set up for ${(WORKLOAD_LABELS[f.workload] || f.workload).toLowerCase()}`, to: 'any' });
    }
    return out;
  }

  /** The figure that ranks profiles for the chosen workload. */
  function rankMetric(p, workload) {
    const m = p.metrics;
    const first = (v) => { const x = parseFloat(String(v == null ? '' : v).replace(/,/g, '')); return Number.isFinite(x) ? x : null; };
    if (workload === 'prose') return { v: first(m.prose_tps), txt: splitMetric(m.prose_tps).big, label: 'prose speed', short: 'prose' };
    if (workload === 'agents') {
      const key = p.max_batch_size === 1 ? 'code_1x_tps' : 'code_max_batch_tps';
      return { v: m[key], txt: fv(m, key), label: 'total speed across sessions', short: 'all sessions' };
    }
    return { v: m.code_1x_tps, txt: fv(m, 'code_1x_tps'), label: 'single-stream coding speed', short: 'coding' };
  }

  function evaluate() {
    const d = state.data;
    const defs = filterDefs(d);
    const f = state.filters;
    const rows = d.profiles.map((p) => ({ p, miss: misses(p, f, defs), rank: rankMetric(p, f.workload) }));
    const by = (a, b) => {
      const va = a.rank.v || 0;
      const vb = b.rank.v || 0;
      if (Math.abs(va - vb) > 0.01 * Math.max(va, vb)) return vb - va;
      return (b.p.context_tokens - a.p.context_tokens) || (b.p.max_batch_size - a.p.max_batch_size) || vb - va;
    };
    const fit = rows.filter((r) => !r.miss.length).sort(by);
    const out = rows.filter((r) => r.miss.length).sort((a, b) => a.miss.length - b.miss.length || by(a, b));
    return { defs, fit, out, all: [...fit, ...out] };
  }

  function renderRigBar(ev) {
    const d = state.data;
    const f = state.filters;
    const count = (k, v) => d.profiles.filter((p) => !misses(p, { ...f, [k]: v }, ev.defs).length).length;
    $('#rig-groups').innerHTML = ev.defs.map((g) => `
      <fieldset class="rg">
        <legend class="rg__k">${esc(g.legend)}</legend>
        <div class="seg">
          ${g.options.map((o) => {
            const n = count(g.key, o.value);
            return `<label class="${n ? '' : 'is-empty'}" title="${n ? `${n} profile${n === 1 ? '' : 's'} fit` : 'No profile fits with your other choices'}"><input type="radio" name="f-${g.key}" value="${esc(o.value)}" ${f[g.key] === o.value ? 'checked' : ''}><span>${esc(o.label)}${o.sub ? ` <small>${esc(o.sub)}</small>` : ''}<b class="seg__n" aria-label="${n} fit">${n}</b></span></label>`;
          }).join('')}
        </div>
      </fieldset>`).join('');
    const pick = (k) => ev.defs.find((x) => x.key === k).options.find((o) => o.value === f[k]) || {};
    const desk = pick('desktop');
    $('#rig-sum-text').textContent = `${desk.label === 'Free card' ? 'Free card' : `${desk.label} desktop`}, ${pick('ram').label} RAM, ${f.ctx === 'any' ? 'any context' : `${pick('ctx').label} context`}, ${f.workload === 'any' ? 'any workload' : (pick('workload').label || '').toLowerCase()}`;
    $('#rig-sum-count').textContent = `${ev.fit.length} of ${d.profiles.length} fit`;
  }

  function renderList(ev, selected) {
    const metricLabel = rankMetric(ev.all[0].p, state.filters.workload).short;
    $('#plist-head').innerHTML = `<span>${ev.fit.length ? `${ev.fit.length} fit, fastest ${esc(metricLabel)} first` : 'None fit; closest first'}</span><span class="plist__cols" aria-hidden="true"><span>Context</span><span>tok/s</span><span>Peak MiB</span></span>`;
    $('#plist').innerHTML = ev.all.map(({ p, miss, rank }) => {
      const [model, variant] = splitName(p.name);
      const on = selected && p.id === selected.p.id;
      return `<li><button type="button" class="prow${miss.length ? ' is-out' : ''}" data-select="${esc(p.id)}" aria-pressed="${on}">
        <span class="prow__mark ${miss.length ? '' : 'is-fit'}" aria-hidden="true"></span>
        <span class="prow__name"><b>${esc(model)}</b> ${esc(variant)}${miss.length ? `<small>${esc(miss.map((x) => x.why).join(', ').replace(/^./, (c) => c.toUpperCase()))}</small>` : ''}</span>
        <span class="prow__cols"><span>${esc(p.context_label)}</span><span>${rank.v == null ? '—' : esc(rank.txt || fmt(rank.v))}</span><span>${esc(fv(p, 'vram_peak_mib'))}</span></span>
      </button></li>`;
    }).join('');
  }

  function vramDiagram(p) {
    const d = state.data;
    const L = cardLimitMiB(d);
    const load = p.vram_after_load_mib;
    const peak = p.vram_peak_mib;
    const limit = L || peak;
    const growth = Math.max(0, peak - load);
    const free = limit - peak;
    const at = (v) => `${Math.min(100, Math.max(0, (v / limit) * 100)).toFixed(3)}%`;
    const sel = Number(state.filters.desktop);
    let ticks = '';
    for (let v = 0; v <= limit; v += 1024) {
      const major = v % 4096 === 0;
      ticks += `<span class="vram__tick${major ? '' : ' vram__tick--minor'}" style="left:${at(v)}"></span>`;
      if (major && limit - v > 2600) ticks += `<span class="vram__tl" style="left:${at(v)}">${v / 1024}</span>`;
    }
    ticks += `<span class="vram__tick" style="left:calc(100% - 1px)"></span><span class="vram__tl vram__tl--end" style="left:100%">${(limit / 1024).toFixed(2)} GiB</span>`;
    const tip = (name, v) => esc(`<div class="tt-title">${esc(name)}</div>${ttRow('', 'MiB', fmt(v))}`);
    return `<section class="vram" aria-labelledby="vram-t-${esc(p.id)}">
      <h3 class="sub" id="vram-t-${esc(p.id)}">VRAM at the measured peak</h3>
      <div class="vram__bar" role="img" aria-label="Model ${fmt(load)} MiB, growth to peak ${fmt(growth)} MiB, ${L ? `${fmt(free)} MiB free of ${fmt(L)}` : `peak ${fmt(peak)} MiB`}">
        <span class="vram__seg vram__seg--load" style="width:${at(load)}" data-tip="${tip('Model load', load)}"></span>
        <span class="vram__seg vram__seg--grow" style="left:${at(load)};width:${at(growth)}" data-tip="${tip('Growth to peak', growth)}"></span>
        ${L ? `<span class="vram__seg vram__seg--free" style="left:${at(peak)};right:0" data-tip="${tip('Free at peak', free)}"></span>` : ''}
      </div>
      <div class="vram__ruler" aria-hidden="true">${ticks}</div>
      <table class="kv-table"><tbody>
        <tr><th scope="row"><i class="sw sw--load"></i>Model load</th><td>${fmt(load)} MiB</td></tr>
        <tr><th scope="row"><i class="sw sw--grow"></i>Growth to peak</th><td>${fmt(growth)} MiB</td></tr>
        ${L ? `<tr class="is-key"><th scope="row"><i class="sw sw--free"></i>Free at peak</th><td>${fmt(free)} MiB</td></tr>` : ''}
      </tbody></table>
      <p class="vram__note">Measured with up to ${fmtGB(p.max_desktop_vram_gb)} GB of desktop on the card. ${sel <= p.max_desktop_vram_gb + 1e-9 ? `Your ${sel <= 0.11 ? 'free card' : `~${fmtGB(sel)} GB desktop`} is within that.` : `Your ~${fmtGB(sel)} GB desktop is more than that.`}</p>
    </section>`;
  }

  function radianceRequirements(p) {
    return `<section>
      <h3 class="sub">Running Radiance</h3>
      <p class="note-line">Use a Linux container with the GPU free. ${esc(servingFamilies()[p.family].requirements)}</p>
      ${p.vram_peak_mib != null ? `<p class="vram__note">The card peaked at ${fv(p, 'vram_peak_mib')} MiB.</p>` : ''}
    </section>`;
  }

  function perfTable(p) {
    const m = p.metrics;
    const n = p.max_batch_size;
    const prose = splitMetric(m.prose_tps);
    const pre = splitMetric(m.prefill_tps);
    const wl = state.filters.workload;
    const rows = [
      { key: 'coding', label: 'Coding, one stream', v: fv(m, 'code_1x_tps') },
      m.cold_prefill_tps != null ? { key: 'cold', label: `Cold prefill, ${fmt(m.cold_prompt_tokens)} tokens`, v: fv(m, 'cold_prefill_tps') } : null,
      n > 1 && m.code_max_batch_tps != null ? { key: 'agents', label: `Coding, ${n} sessions together`, v: fv(m, 'code_max_batch_tps') } : null,
      prose.big ? { key: 'prose', label: 'Prose, sampled', v: prose.big } : null,
      pre.big ? { key: 'prefill', label: `Prompt processing${pre.rest ? ` ${pre.rest.replace(/^@\s*/, 'at ').replace(/\s*\([^)]*\)\s*$/, '')}` : ''}`, v: pre.big } : null,
      m.prefill_252k_tps != null ? { key: 'prefill252', label: 'Prompt processing at 252k', v: fv(m, 'prefill_252k_tps') } : null,
    ].filter(Boolean);
    const hot = wl === 'prose' ? 'prose' : wl === 'agents' && n > 1 ? 'agents' : 'coding';
    return `<section aria-labelledby="perf-t-${esc(p.id)}">
      <h3 class="sub" id="perf-t-${esc(p.id)}">Measured speed <span class="sub__u">tok/s</span></h3>
      <table class="kv-table kv-table--perf"><tbody>${rows.map((r) => `<tr class="${r.key === hot ? 'is-key' : ''}"><th scope="row">${esc(r.label)}</th><td>${esc(r.v == null ? '—' : r.v)}</td></tr>`).join('')}</tbody></table>
      ${isRadiance(p) ? `<p class="note-line">Median of three short Python prompts.${m.cold_prefill_tps ? ' One cold prefill run.' : ''}</p>` : ''}
    </section>`;
  }

  /** "Drop vision, keep 1M" style labels for the changes that make a profile fit. */
  function wayLabel(miss, optLabel) {
    const f = state.filters;
    const keep = [];
    if (f.ctx !== 'any' && !miss.some((x) => x.key === 'ctx')) keep.push(optLabel('ctx', f.ctx));
    const words = miss.map((x) => {
      if (x.key === 'workload') return `Drop ${(WORKLOAD_LABELS[f.workload] || f.workload).toLowerCase()}`;
      if (x.key === 'ctx') return `Use ${optLabel('ctx', x.to)} context`;
      if (x.key === 'desktop') return x.to === '0.1' || Number(x.to) <= 0.11 ? 'Free the card' : `Shrink the desktop to ${optLabel('desktop', x.to).toLowerCase()}`;
      return `Use ${optLabel('ram', x.to)} RAM`;
    });
    return `${words.join(', ')}${keep.length ? `, keep ${keep.join(' and ')}` : ''}`;
  }

  function inspector(row, ev, nearest) {
    const p = row.p;
    const candidates = session.models.filter(model => model.served_model === servingFamilies()[p.family]?.served_model);
    const library = candidates.find(model => model.id === p.id) || candidates.find(model => Object.values(model.modes || {}).some(mode => mode.context === p.max_seq_len))
      || (candidates.length === 1 ? candidates[0] : null);
    const m = p.metrics;
    const [model, variant] = splitName(p.name);
    const modes = Object.keys(p.commands);
    const mode = modes.includes(state.filters.mode) ? state.filters.mode : modes[0];
    const cmd = p.commands[mode];
    const n = p.max_batch_size;
    const facts = [
      `${p.context_label} context`,
      `${n} session${n === 1 ? '' : 's'}`,
      p.vision ? 'vision' : 'no vision',
      p.tools ? 'tool calls' : null,
      `${fv(p, 'disk_gb')} GB on disk`,
      `${p.min_ram_gb} GB RAM`,
    ].filter(Boolean).join(', ');
    let status;
    if (nearest) {
      const optLabel = (k, v) => ((ev.defs.find((g) => g.key === k).options.find((o) => o.value === v)) || {}).label || v;
      const min = ev.out[0].miss.length;
      const seen = new Set();
      const ways = ev.out.filter((r) => r.miss.length === min).map((r) => ({ r, sig: r.miss.map((x) => x.key).join("&") })).filter((w) => !seen.has(w.sig) && seen.add(w.sig)).slice(0, 3);
      status = `<div class="callout callout--warn" role="status"><p><b>Nothing fits all your choices.</b> ${ways.length > 1 ? 'Each of these changes would make one fit:' : 'This change would make one fit:'}</p>
        <ul class="ways">${ways.map((w) => `<li><button type="button" class="btn btn--sm" data-relax="${esc(w.r.miss.map((x) => x.key).join(','))}" data-to="${esc(w.r.miss.map((x) => x.to).join(','))}">${esc(wayLabel(w.r.miss, optLabel))}</button><span>gives ${esc(splitName(w.r.p.name).join(' '))}</span></li>`).join('')}</ul></div>`;
    } else if (row.miss.length) {
      status = `<p class="insp__why is-bad"><span class="dot dot--bad" aria-hidden="true"></span>Doesn't fit your rig: ${esc(row.miss.map((x) => x.why).join(', '))}.</p>`;
    } else if (ev.fit[0] && ev.fit[0].p.id === p.id) {
      const r = rankMetric(p, state.filters.workload);
      const top = ev.fit.reduce((a, x) => ((x.rank.v || 0) > (a.rank.v || 0) ? x : a), ev.fit[0]);
      const tie = top.p.id !== p.id && top.rank.v && r.v != null;
      status = `<p class="insp__why"><span class="dot dot--ok" aria-hidden="true"></span>${ev.fit.length < 2 ? 'The only profile that fits your rig.'
        : tie ? `Best fit: within 1% of the fastest ${esc(r.short)} speed (${esc(fmtFixed(r.v, 1))} vs ${esc(fmtFixed(top.rank.v, 1))} tok/s) with ${p.context_tokens > top.p.context_tokens ? `a longer ${esc(p.context_label)} context` : `${p.max_batch_size} sessions`}.`
          : `Best fit: highest measured ${esc(r.label)} for your rig.`}</p>`;
    } else {
      status = `<p class="insp__why"><span class="dot dot--ok" aria-hidden="true"></span>Fits your rig. <button type="button" class="link-btn" data-select="${esc(ev.fit[0].p.id)}">Show the best fit</button></p>`;
    }
    const notes = [
      m.code_1x_range ? `Coding, one stream: ${m.code_1x_range}.` : null,
      m.code_max_batch_range && n > 1 ? `Coding, ${n} sessions: ${m.code_max_batch_range}.` : null,
      m.prose_tps ? `Prose: ${m.prose_tps}.` : null,
      m.prefill_tps ? `Prompt processing: ${m.prefill_tps}.` : null,
      ...(p.caveats || []),
      !isRadiance(p) && 'The VRAM peak is the card-wide figure from the source run, so it already includes the desktop that was on the card then.',
    ].filter(Boolean);
    const specs = [
      ['Quant', p.quant], [isRadiance(p) ? 'max-model-len' : 'max_seq_len', String(p.max_seq_len)], ['KV cache', p.kv_cache],
      [isRadiance(p) ? 'max-num-batched-tokens' : 'chunk_size', p.chunk_size == null ? null : String(p.chunk_size)], ['Drafter', p.drafter], ['CPU split', p.cpu_split],
      ['Alloc retries', m.alloc_retries],
    ].filter(([, v]) => v != null && v !== '');
    return `<article class="insp" aria-labelledby="insp-name">
      ${status}
      <header class="insp__head">
        <h2 class="insp__name" id="insp-name" tabindex="-1">${esc(model)} <span>${esc(variant)}</span></h2>
        <p class="insp__facts">${esc(facts)}</p>
      </header>
      ${nearest ? '<p class="insp__pick">Choose one of the changes above to get its launch command.</p>' : `<section class="launch" aria-label="Launch">
        ${managed ? `<p class="launch__next">${library ? `<button type="button" class="btn btn--primary" data-library="${esc(library.id)}">View in Library</button>` : ''}
          <button type="button" class="link-btn" data-setup-profile="${esc(p.id)}">Set up a client</button></p>
          <details class="disc manual"><summary>Run from the terminal</summary>` : ''}
        <div class="launch__modes" role="group" aria-label="How to run it">${modes.map((k) => `<button type="button" class="chip" data-mode="${esc(k)}" aria-pressed="${k === mode}">${esc((MODE_LABELS[k] || { label: k }).label)}</button>`).join('')}</div>
        <div class="launch__row">
          <pre class="launch__cmd"><span aria-hidden="true">$ </span><code>${esc(cmd)}</code></pre>
          <button type="button" class="btn btn--primary launch__copy" data-copy="${esc(cmd)}" aria-label="Copy launch command"><span>Copy</span></button>
        </div>
        <p class="launch__note">${servingFamilies()[p.family]?.local_build ? 'On Fedora 45, run <code>container/wave3/build.sh</code> once with the same container engine. ' : ''}${esc((MODE_LABELS[mode] || {}).note || '')}</p>
        ${managed ? '</details>' : `<p class="launch__next"><button type="button" class="link-btn" data-setup-profile="${esc(p.id)}">Set up a client</button><a class="link-btn" href="#activity">Open Activity</a></p>`}
      </section>`}
      <div class="insp__grid">${isRadiance(p) ? radianceRequirements(p) : vramDiagram(p)}${perfTable(p)}</div>
      <details class="disc"><summary>Configuration and measurement notes</summary>
        <div class="insp__more">
          <table class="kv-table"><tbody>${specs.map(([k, v]) => `<tr><th scope="row">${esc(k)}</th><td>${esc(v)}</td></tr>`).join('')}</tbody></table>
          <ul class="notes">${notes.map((x) => `<li>${esc(x)}</li>`).join('')}</ul>
        </div>
        ${sourceLine(p.source)}
      </details>
    </article>`;
  }

  function renderPicker() {
    const ev = evaluate();
    let row = ev.all.find((r) => r.p.id === state.selectedId) || null;
    const nearest = !ev.fit.length && !row;
    if (!row) row = ev.fit[0] || ev.out[0];
    state.heroId = row.p.id;
    renderRigBar(ev);
    renderList(ev, row);
    $('#insp').innerHTML = inspector(row, ev, nearest);
  }

  let manualFilters, pickerMode;
  function initPicker() {
    const d = state.data;
    const defs = filterDefs(d);
    const def = defaultFilters(defs, d);
    const modes = Object.keys(d.profiles[0].commands);
    const saved = demo ? null : storageGet(LS_FILTERS, null);
    manualFilters = !!saved;
    pickerMode = session.mode;
    state.filters = { ...def };
    if (saved && typeof saved === 'object' && !Array.isArray(saved)) {
      defs.forEach((f) => { if (f.options.some((o) => o.value === saved[f.key])) state.filters[f.key] = saved[f.key]; });
      if (modes.includes(saved.mode)) state.filters.mode = saved.mode;
    }
    $('#view-picker').innerHTML = `
      <h1 class="sr-only">Recipes</h1>
      <details class="rig" id="rig" open>
        <summary class="rig__sum"><span class="rig__k">Your rig</span><span id="rig-sum-text"></span><span class="rig__count" id="rig-sum-count"></span><span class="rig__edit">Change</span></summary>
        <form class="rig__bar" aria-label="Your rig">
          <div class="rig__groups" id="rig-groups"></div>
          <button type="button" class="link-btn" id="filters-reset">Reset</button>
        </form>
      </details>
      <div class="wb">
        <div class="wb__detail" id="insp"></div>
        <section class="wb__list" aria-labelledby="plist-title">
          <h2 class="sr-only" id="plist-title">Profiles</h2>
          <div class="plist__head" id="plist-head"></div>
          <ul class="plist" id="plist"></ul>
        </section>
      </div>`;
    if (host.clientWidth <= 760) $('#rig').open = false;
    const save = () => {
      manualFilters = true;
      if (!demo) storageSet(LS_FILTERS, state.filters);
    };
    $('#rig-groups').addEventListener('change', (e) => {
      const t = e.target;
      if (t.type !== 'radio') return;
      state.filters[t.name.replace(/^f-/, '')] = t.value;
      state.selectedId = null;
      save();
      renderPicker();
      const again = $(`input[name="${CSS.escape(t.name)}"][value="${CSS.escape(t.value)}"]`);
      if (again) again.focus({ preventScroll: true });
    });
    $('#filters-reset').addEventListener('click', () => {
      manualFilters = false;
      state.filters = defaultFilters(defs, d);
      state.selectedId = null;
      if (!demo) storageSet(LS_FILTERS, null);
      renderPicker();
    });
    $('#view-picker').addEventListener('click', (e) => {
      const relax = e.target.closest('[data-relax]');
      if (relax) {
        const ks = relax.dataset.relax.split(',');
        const vs = relax.dataset.to.split(',');
        ks.forEach((k, i) => { state.filters[k] = vs[i]; });
        save();
        renderPicker();
        $('#insp-name').focus({ preventScroll: true });
        return;
      }
      const mb = e.target.closest('[data-mode]');
      if (mb) {
        state.filters.mode = mb.dataset.mode;
        save();
        renderPicker();
        if (managed) $('.manual').open = true;
        const again = $(`[data-mode="${CSS.escape(state.filters.mode)}"]`);
        if (again) again.focus({ preventScroll: true });
        return;
      }
      const sb = e.target.closest('[data-select]');
      if (sb) {
        state.selectedId = sb.dataset.select;
        renderPicker();
        const ins = $('#insp');
        if (ins.getBoundingClientRect().top < 0 || ins.getBoundingClientRect().top > window.innerHeight * 0.6) ins.scrollIntoView({ behavior: 'smooth', block: 'start' });
        $('#insp-name').focus({ preventScroll: true });
      }
    });
    renderPicker();
  }

  // ══════════════════════════════════════════════════════════════════════
  // Benchmarks: one question per view
  // ══════════════════════════════════════════════════════════════════════
  function renderComparison() {
    const rows = [...state.data.comparison, ...state.data.profiles.filter(isRadiance).map(p => ({
      id:p.id, model:p.model, variant:splitName(p.name)[1] + ' · ' + p.context_label,
      kld:null, decode:p.metrics.code_1x_tps, prefill:null
    }))];
    const metric = state.comparison || 'decode';
    rows.sort((a,b) => metric === 'kld' ? (a.kld ?? Infinity) - (b.kld ?? Infinity) : (b[metric] ?? -1) - (a[metric] ?? -1));
    const headings = {kld:'KLD', decode:'Decode', prefill:'Prefill'};
    const buttons = Object.entries(headings).map(([key,label]) => {
      const direction = key === 'kld' ? 'ascending' : 'descending';
      return `<th class="num" scope="col" ${key === metric ? `aria-sort="${direction}"` : ''}>
        <button class="link-btn" data-sort="${key}">${label}${key === metric ? (key === 'kld' ? ' ↑' : ' ↓') : ''}</button></th>`;
    }).join('');
    return `<header class="sec-head"><h2 class="sr-only">Model comparison</h2>
      <p class="lede">Single-stream code generation and long-prompt prefill on a 16 GB RX 9070 XT. Speeds in tok/s.</p></header>
      <div class="tbl-wrap"><table class="tbl comparison">
        <thead><tr><th scope="col">Model</th>${buttons}</tr></thead>
        <tbody>${rows.map(row => `<tr><th scope="row">${managed
          ? `<button type="button" class="link-btn" data-library="${esc(row.id)}" title="View in Library">${esc(row.model)}</button>`
          : esc(row.model)}<small>${esc(row.variant)}</small></th>
          <td class="num">${row.kld == null ? '—' : fv(row,'kld')}</td>
          ${['decode','prefill'].map(key => row[key] == null ? '<td class="num">—</td>' : `<td class="num"><span class="rate">
            <span style="width:${100 * row[key] / Math.max(...rows.map(r => r[key] ?? 0))}%"></span>${fmt(row[key])}</span></td>`).join('')}</tr>`).join('')}</tbody>
      </table></div>
      <p class="note-line">Compare KLD only within the same model and evaluation. Lower is closer to the original weights. A dash means no comparable measurement. Radiance decode uses three short Python prompts. Its single cold prefill runs use a different workload and appear only in recipe details.</p>
      <p class="source"><a href="${esc(state.data.meta.repo_url)}/blob/main/docs/companion.md#benchmark-notes" target="_blank" rel="noopener noreferrer">Measurements and model cards ↗</a></p>`;
  }

  const BENCH_TABS = [
    { id:'comparison', label:'Model comparison', key:null },
    { id: 'fastest', label: 'Which profile is fastest?', key: null },
    { id: 'context', label: 'What does long context cost?', key: 'context_scaling_1m' },
    { id: 'headroom', label: 'What does desktop headroom cost?', key: 'split_desktop_ab' },
    { id: 'versions', label: 'How did speed change by version?', key: 'version_progression' },
    { id: 'radiance', label: 'How does it compare to Radiance?', key: 'radiance_h2h' },
    { id: 'chunk', label: 'Does chunk_size matter?', key: 'chunk_size_ab' },
    { id: 'drafter', label: 'Which drafter is faster?', key: 'drafter_ab' },
    { id: 'quality', label: 'Does the quantization cost accuracy?', key: 'gpqa_diamond' },
  ];

  const RANK_BY = [
    { id: 'code', label: 'Coding, one stream', get: (p) => p.metrics.code_1x_tps, show: (p) => fv(p.metrics, 'code_1x_tps') },
    { id: 'sessions', label: 'All sessions together', get: (p) => (p.max_batch_size > 1 ? p.metrics.code_max_batch_tps : p.metrics.code_1x_tps), show: (p) => (p.max_batch_size > 1 ? `${fv(p.metrics, 'code_max_batch_tps')} (${p.max_batch_size}×)` : `${fv(p.metrics, 'code_1x_tps')} (1×)`) },
    { id: 'prose', label: 'Prose', get: (p) => parseFloat(String(p.metrics.prose_tps || '').replace(/,/g, '')) || null, show: (p) => splitMetric(p.metrics.prose_tps).big || '—' },
    { id: 'prefill', label: 'Prompt processing', get: (p) => parseFloat(String(p.metrics.prefill_tps || '').replace(/,/g, '')) || null, show: (p) => splitMetric(p.metrics.prefill_tps).big || '—', sub: (p) => { const t = String(p.metrics.prefill_tps || ''); const m = t.match(/@\s*([\d.,]+k(?:–[\d.,]+k)?)/) || t.match(/\(([\d.]+k)\b/); return m ? `${m[1]} prompt` : ''; } },
  ];

  function renderFastest() {
    const by = RANK_BY.find((x) => x.id === state.rankBy) || RANK_BY[0];
    const defs = filterDefs(state.data);
    const P = state.data.profiles.map((p) => ({ p, v: by.get(p), miss: misses(p, state.filters, defs) }))
      .filter(({ v }) => v != null).sort((a, b) => b.v - a.v);
    const max = Math.max(...P.map((x) => x.v || 0));
    const L = cardLimitMiB(state.data);
    return `<header class="sec-head sec-head--bench"><h2>Which profile is fastest?</h2>
        <p class="lede">Measured on the same RX 9070 XT. A green dot marks profiles that fit your rig.</p>
        ${P.some(({ p }) => isRadiance(p)) ? '<p class="note-line">Radiance figures come from separate tests with three short Python prompts. A dash means peak VRAM was not recorded.</p>' : ''}</header>
      <div class="seg seg--btn seg--rank" role="group" aria-label="Rank by">${RANK_BY.map((x) => `<button type="button" data-rankby="${x.id}" aria-pressed="${x.id === by.id}">${esc(x.label)}</button>`).join('')}</div>
      <div class="tbl-wrap"><table class="tbl tbl--rank">
        <thead><tr><th scope="col">Profile</th><th scope="col" class="num">${esc(by.label)} <small>tok/s</small></th><th scope="col" class="num hide-md">Context</th><th scope="col" class="num hide-sm">Peak MiB</th><th scope="col" class="num hide-md">Free MiB</th></tr></thead>
        <tbody>${P.map(({ p, v, miss }) => {
          const [model, variant] = splitName(p.name);
          return `<tr${miss.length ? ' class="is-out"' : ''}>
            <th scope="row"><span class="prow__mark ${miss.length ? '' : 'is-fit'}" title="${miss.length ? esc(`Doesn't fit: ${miss.map((x) => x.why).join(', ')}`) : 'Fits your rig'}"><span class="sr-only">${miss.length ? "Doesn't fit your rig" : 'Fits your rig'}</span></span><button type="button" class="link-btn tbl__open" data-open-profile="${esc(p.id)}"><b>${esc(model)}</b> ${esc(variant)}</button></th>
            <td class="num"><span class="inbar"><span style="width:${v && max ? (v / max) * 100 : 0}%"></span></span>${esc(by.show(p))}${by.sub && by.sub(p) ? ` <small>${esc(by.sub(p))}</small>` : ''}</td>
            <td class="num hide-md">${esc(p.context_label)}</td>
            <td class="num hide-sm">${esc(fv(p, 'vram_peak_mib'))}</td>
            <td class="num hide-md">${L && p.vram_peak_mib != null ? fmt(L - p.vram_peak_mib) : '—'}</td>
          </tr>`;
        }).join('')}</tbody>
      </table></div>
      <p class="note-line">Open a profile for launch commands and measurement notes.</p>`;
  }

  function benchHead(b) {
    const m = String(b.title).match(/^(.*\S)\s*\(([^()]*)\)\s*$/);
    const title = m ? m[1] : b.title;
    const cond = [m ? `Settings: ${m[2]}.` : '', b.subtitle || ''].filter(Boolean);
    return `<header class="sec-head sec-head--bench"><h2>${esc(title)}</h2>${cond.length ? `<details class="method"><summary>Test conditions</summary>${cond.map((x) => `<p>${esc(x)}</p>`).join('')}</details>` : ''}</header>`;
  }
  const fig = (title, sub, legendHtml, body) => `
    <figure class="fig">
      <figcaption class="fig__cap"><h3 class="fig__title">${esc(title)}</h3>${sub ? `<p class="fig__sub">${esc(sub)}</p>` : ''}${legendHtml || ''}</figcaption>
      ${body}
    </figure>`;

  function renderScaling(b) {
    const rows = b.rows;
    const cats = rows.map((r) => ({ label: r.depth, sub: [`c2048 ${fv(r, 'tokens_c2048')}`, `c1024 ${fv(r, 'tokens_c1024')}`] }));
    const series = [
      { name: 'chunk 2048', tip: 'e900f844, chunk_size 2048', short: 'c2048', color: C.s1, ...col(rows, 'prefill_c2048_tps') },
      { name: 'chunk 1024', tip: 'e900f844, chunk_size 1024', short: 'c1024', color: C.s2, ...col(rows, 'prefill_c1024_tps') },
      { name: 'chunk 1024, older build', tip: 'ba40190, chunk_size 1024', short: 'ba40190', color: C.s3, dash: true, ...col(rows, 'prefill_ba40190_tps') },
    ];
    const decSeries = [
      { name: 'Coding, chunk 1024', color: C.s1, ...col(rows, 'code_decode_c1024_tps') },
      { name: 'Prose T=0.7, chunk 1024', color: C.s2, ...col(rows, 'prose_decode_c1024_t07_tps') },
    ];
    const c2048Row = rows.filter((r) => r.code_decode_c2048_tps != null);
    const needles = Array.from(new Set(rows.map((r) => `${r.needles_c1024}`)));
    const peaks = rows.map((r) => r.peak_vram_c1024_mib).filter((v) => v != null);
    const first = rows[0];
    const last = rows[rows.length - 1];
    const c2048 = rows.map((r) => r.prefill_c2048_tps);
    const spread = ((Math.max(...c2048) - Math.min(...c2048)) / Math.max(...c2048)) * 100;
    const tokRatio = last.tokens_c2048 / first.tokens_c2048;
    const L = cardLimitMiB(state.data);

    return `${benchHead(b)}
      <div class="grid-2">
        ${fig('Prefill throughput vs context depth', `chunk_size 2048 stays within ${fmtFixed(spread, 1)}% across a ${fmtFixed(tokRatio, 1)}× token jump`, legend(series),
          chartSlot('scaling-prefill', (w) => lineChart({ id: 'sp', categories: cats, series, unit: 'tok/s', unitShort: 'tok/s', height: 310, labelFirst: true, aria: 'Prefill tokens per second by context depth',
            extraTip: (i) => ttRow('', 'c1024 needles · peak', `${rows[i].needles_c1024} · ${fv(rows[i], 'peak_vram_c1024_mib')} MiB`) + ttRow('', 'c2048 needles · peak', `${rows[i].needles_c2048}${rows[i].peak_vram_c2048_mib != null ? ` · ${fv(rows[i], 'peak_vram_c2048_mib')} MiB` : ''}`) }, w)))}
        ${fig('Decode speed at depth', `Chunk 1024 climb with 3 needles and a 320-token Python prompt.${c2048Row.length ? ` The separate chunk 2048 run decoded ${c2048Row.map((r) => `${fv(r, 'code_decode_c2048_tps')} tok/s at ${r.depth}`).join(', ')}.` : ''}`, legend(decSeries, true),
          chartSlot('scaling-decode', (w) => barChart({ id: 'sd', categories: cats.map((c) => ({ label: c.label })), series: decSeries, unit: 'tok/s', unitShort: 'tok/s', height: 310, aria: 'Decode tokens per second by context depth' }, w)))}
      </div>
      <p class="summary-line">Needles found: <b>${esc(needles.join(', '))}</b> at every depth. Peak VRAM with chunk 1024: <b>${fmt(Math.min(...peaks))}–${fmt(Math.max(...peaks))} MiB</b>${L ? `, leaving ${fmt(L - Math.max(...peaks))} MiB or more free` : ''}.</p>
      ${b.highlights && b.highlights.length ? `<ul class="notes notes--findings">${b.highlights.map((h) => `<li>${esc(h)}</li>`).join('')}</ul>` : ''}
      ${dataTable([
        { key: 'depth', label: 'Depth' },
        { key: 'tokens_c2048', label: 'Tok c2048' },
        { key: 'prefill_c2048_tps', label: 'Prefill c2048' },
        { key: 'tokens_c1024', label: 'Tok c1024' },
        { key: 'prefill_c1024_tps', label: 'Prefill c1024' },
        { key: 'prefill_ba40190_tps', label: 'Prefill ba40190' },
        { key: 'code_decode_c1024_tps', label: 'Code c1024' },
        { key: 'code_decode_c2048_tps', label: 'Code c2048' },
        { key: 'prose_decode_c1024_t07_tps', label: 'Prose c1024' },
        { key: 'peak_vram_c1024_mib', label: 'Peak c1024 MiB' },
        { key: 'peak_vram_c2048_mib', label: 'Peak c2048 MiB' },
        { key: 'needles_c1024', label: 'Needles c1024' },
        { key: 'needles_c2048', label: 'Needles c2048' },
      ], rows)}
      ${sourceLine(b.source)}`;
  }

  function renderProgression(b) {
    const rows = b.rows;
    const short = (s) => String(s).split(' ')[0];
    const cats = rows.map((r) => ({ label: short(r.base), sub: [r.date, `${r.patch_commits} patches`], subShort: [String(r.date).slice(5), `${r.patch_commits}p`] }));
    const pre = [
      { name: 'Qwen4 prefill @ 64k', color: C.s1, ...col(rows, 'qwen4_prefill_64k_tps') },
      { name: 'Qwen4 prefill @ 128k', color: C.s2, ...col(rows, 'qwen4_prefill_128k_tps') },
    ];
    const dec = [
      { name: 'Code 1×', color: C.s1, ...col(rows, 'qwen4_code_1x_tps') },
      { name: 'Code 4×', color: C.s2, ...col(rows, 'qwen4_code_4x_tps') },
      { name: 'Prose T=0.7', color: C.s3, ...col(rows, 'qwen4_prose_t07_tps') },
    ];
    const other = [
      { name: 'Qwen3.8 prefill @ 30k', color: C.s2, ...col(rows, 'qwen38_prefill_30k_tps') },
      { name: 'Inkling prefill @ 64k', color: C.s3, ...col(rows, 'inkling_prefill_64k_tps') },
    ];
    return `${benchHead(b)}
      <div class="grid-2">
        ${fig('Qwen4 prefill by base', 'Fresh prefill through live TabbyAPI', legend(pre, true),
          chartSlot('prog-prefill', (w) => barChart({ id: 'pp', categories: cats, series: pre, unit: 'tok/s', unitShort: 'tok/s', height: 290, aria: 'Qwen4 prefill by base' }, w)))}
        ${fig('Qwen4 decode by base', 'Coding single-stream, 4-slot aggregate and prose', legend(dec, true),
          chartSlot('prog-decode', (w) => barChart({ id: 'pd', categories: cats, series: dec, unit: 'tok/s', unitShort: 'tok/s', height: 290, aria: 'Qwen4 decode by base' }, w)))}
      </div>
      ${fig('Qwen3.8-27B and Inkling prompt processing', 'The other recipes across the same bases', legend(other, true),
        chartSlot('prog-other', (w) => barChart({ id: 'po', categories: cats, series: other, unit: 'tok/s', unitShort: 'tok/s', height: 260, aria: 'Qwen3.8 and Inkling prefill by base' }, w)))}
      ${dataTable([
        { key: 'base', label: 'Base' },
        { key: 'date', label: 'Date' },
        { key: 'patch_commits', label: 'Patches' },
        { key: 'qwen4_code_1x_tps', label: 'Q4 code 1×' },
        { key: 'qwen4_code_4x_tps', label: 'Q4 code 4×' },
        { key: 'qwen4_prose_t07_tps', label: 'Q4 prose' },
        { key: 'qwen4_prefill_64k_tps', label: 'Q4 pf 64k' },
        { key: 'qwen4_prefill_128k_tps', label: 'Q4 pf 128k' },
        { key: 'qwen4_load_vram_mib', label: 'Q4 load MiB' },
        { key: 'qwen38_prefill_30k_tps', label: 'Q3.8 pf 30k' },
        { key: 'inkling_prefill_64k_tps', label: 'Inkling pf 64k' },
        { key: 'notes', label: 'Notes', txt: true, render: (v) => esc(v) },
      ], rows)}
      ${sourceLine(b.source)}`;
  }

  const H2H_SYS = [
    { key: 'exl3_e900f844', name: 'EXL3 e900f844', short: 'EXL3', color: C.s1 },
    { key: 'radiance_iq4r', name: 'Radiance iq4r', short: 'Rad iq4r', color: C.s2 },
    { key: 'radiance_iq3r', name: 'Radiance iq3r', short: 'Rad iq3r', color: C.s3 },
  ];

  function h2hTable(rows, caption) {
    if (!rows.length) return '';
    return `<div class="tbl-wrap"><table class="tbl tbl--h2h"><caption>${esc(caption)}</caption>
      <thead><tr><th scope="col">Metric</th>${H2H_SYS.map((x, i) => `<th scope="col" class="num"><span class="hide-sm">${esc(x.name)}</span><span class="show-sm">${esc(x.short)}</span></th>${i ? '' : '<th scope="col" class="num"><span class="hide-sm">vs best Radiance</span><span class="show-sm">vs best</span></th>'}`).join('')}</tr></thead>
      <tbody>${rows.map((r) => {
        const vals = H2H_SYS.map((x) => r[x.key]);
        const best = r.higher_is_better ? Math.max(...vals) : Math.min(...vals);
        const others = vals.slice(1);
        const ob = r.higher_is_better ? Math.max(...others) : Math.min(...others);
        const exl = vals[0];
        const ratio = exl > 0 && ob > 0 ? (r.higher_is_better ? exl / ob : ob / exl) : null;
        const unit = r.unit === 'seconds' ? 's' : r.unit;
        const mm = String(r.metric).match(/^(.*?)\s*(\(.*\))\s*$/);
        const name = mm ? `${esc(mm[1])} <small>${esc(unit)}</small><span class="h2h__q">${esc(mm[2])}</span>` : `${esc(r.metric)} <small>${esc(unit)}</small>`;
        return `<tr><th scope="row">${name}</th>${H2H_SYS.map((x, i) => `<td class="num${r[x.key] === best ? ' is-win' : ''}">${esc(fv(r, x.key))}</td>${i ? '' : `<td class="num ${ratio != null && ratio >= 1 ? 'is-up' : 'is-down'}">${ratio == null ? '—' : `${fmtFixed(ratio, 2)}×`}</td>`}`).join('')}</tr>`;
      }).join('')}</tbody></table></div>`;
  }

  function renderRadiance(b) {
    const t = b.tradeoffs || {};
    const up = b.rows.filter((r) => r.higher_is_better !== false);
    const down = b.rows.filter((r) => r.higher_is_better === false);
    return `${benchHead(b)}
      ${h2hTable(up, 'Higher is better')}
      ${h2hTable(down, 'Lower is better')}
      <p class="note-line">Bold marks the best value in each row. "vs best Radiance" is EXL3 relative to the better Radiance build; above 1× means EXL3 is ahead.</p>
      <div class="tradeoffs">
        <div><h3 class="sub">When Radiance wins</h3><ul class="notes">${(t.when_radiance_wins || []).map((x) => `<li>${esc(x)}</li>`).join('')}</ul></div>
        <div><h3 class="sub">When EXL3 wins</h3><ul class="notes">${(t.when_exl3_wins || []).map((x) => `<li>${esc(x)}</li>`).join('')}</ul></div>
      </div>
      ${sourceLine(b.source)}`;
  }

  function renderChunk(b) {
    const rows = b.rows;
    const gains = rows.map((r) => r.gain_pct);
    const max = Math.max(...rows.flatMap((r) => [r.chunk_1024_tps, r.chunk_2048_tps]));
    const s = [{ name: 'chunk_size 2048', color: C.s1 }, { name: 'chunk_size 1024', color: C.s3 }];
    return `${benchHead(b)}
      <div class="toolbar">${legend(s, true)}<span class="hrow__meta">prefill gain <b class="win">${signed(Math.min(...gains))}% to ${signed(Math.max(...gains))}%</b></span></div>
      <div class="rows">${rows.map((r) => `<div class="hrow">
        <div><div class="hrow__metric">${esc(r.workload)}</div>
          <div class="hrow__meta"><b class="win">${signed(r.gain_pct)}% prefill</b></div></div>
        ${hbarGroup([
          { name: 'chunk_size 2048', short: 'c2048', color: C.s1, value: r.chunk_2048_tps, display: `${fv(r, 'chunk_2048_tps')} tok/s`, win: r.chunk_2048_tps >= r.chunk_1024_tps },
          { name: 'chunk_size 1024', short: 'c1024', color: C.s3, value: r.chunk_1024_tps, display: `${fv(r, 'chunk_1024_tps')} tok/s`, win: r.chunk_1024_tps > r.chunk_2048_tps },
        ], max)}
      </div>`).join('')}</div>
      ${dataTable([
        { key: 'workload', label: 'Workload' },
        { key: 'chunk_1024_tps', label: 'chunk 1024 tok/s' },
        { key: 'chunk_2048_tps', label: 'chunk 2048 tok/s' },
        { key: 'gain_pct', label: 'Gain %', render: (v) => `${signed(v)}%` },
      ], rows)}
      ${sourceLine(b.source)}`;
  }

  function renderSplit(b) {
    const rows = b.rows;
    const L = cardLimitMiB(state.data);
    const deskKey = Object.keys(rows[0]).find((k) => /^fits_\d+_mib_desktop$/.test(k));
    const deskMiB = deskKey ? Number(deskKey.match(/\d+/)[0]) : null;
    const deskLabel = deskMiB ? `${fmt(deskMiB)} MiB desktop` : 'desktop';
    const cats = rows.map((r) => ({ label: `SPLIT=${r.split}`, sub: [`${r.gpu_experts} GPU`, `${r.cpu_experts} CPU`] }));
    const vram = [
      { name: 'Server VRAM after load', color: C.s3, ...col(rows, 'server_vram_mib') },
      { name: 'Card peak · free card', color: C.s2, ...col(rows, 'peak_free_card_mib') },
      { name: `Card peak · ${deskLabel}`, color: C.s1, texture: true, ...col(rows, 'peak_1900_mib_desktop') },
    ];
    const dec = [
      { name: 'Code 1×', color: C.s1, ...col(rows, 'code_1x_tps') },
      { name: 'Code 4×', color: C.s2, ...col(rows, 'code_4x_tps') },
    ];
    return `${benchHead(b)}
      <div class="fitline">${rows.map((r) => `<span><b>SPLIT=${esc(r.split)}</b><span class="status ${r.fits_1900_mib_desktop ? 'status--ok' : 'status--bad'}">${r.fits_1900_mib_desktop ? 'Fits' : 'No fit'}</span>${r.fits_1900_mib_desktop ? `${fv(r, 'spare_1900_mib')} MiB spare next to ${esc(deskLabel)}` : `does not fit next to ${esc(deskLabel)}`}</span>`).join('')}</div>
      <div class="grid-2">
        ${fig('VRAM by SPLIT', L ? `Dashed line marks the ${fmt(L)} MiB card limit` : '', legend(vram, true),
          chartSlot('split-vram', (w) => barChart({ id: 'sv', categories: cats, series: vram, unit: 'MiB', unitShort: 'MiB', height: 300, refLine: L ? { value: L, label: `${fmt(L)} MiB limit` } : null, aria: 'VRAM by split',
            extraTip: (i) => ttRow('', 'host RAM drop', `${fv(rows[i], 'ram_drop_gb')} GB`) }, w)))}
        ${fig('Decode by SPLIT', 'More CPU experts → lower decode, more desktop headroom', legend(dec, true),
          chartSlot('split-dec', (w) => barChart({ id: 'sdec', categories: cats, series: dec, unit: 'tok/s', unitShort: 'tok/s', height: 300, aria: 'Decode by split' }, w)))}
      </div>
      ${dataTable([
        { key: 'split', label: 'SPLIT' },
        { key: 'gpu_experts', label: 'GPU experts' },
        { key: 'cpu_experts', label: 'CPU experts' },
        { key: 'server_vram_mib', label: 'Server MiB' },
        { key: 'peak_free_card_mib', label: 'Peak free card' },
        { key: 'fits_1900_mib_desktop', label: `Fits ${deskLabel}`, render: (v) => (v ? 'yes' : 'no'), cls: (r) => (r.fits_1900_mib_desktop ? 'win' : '') },
        { key: 'peak_1900_mib_desktop', label: 'Peak w/ desktop' },
        { key: 'spare_1900_mib', label: 'Spare MiB' },
        { key: 'code_1x_tps', label: 'Code 1×' },
        { key: 'code_4x_tps', label: 'Code 4×' },
        { key: 'ram_drop_gb', label: 'RAM drop GB' },
      ], rows)}
      ${sourceLine(b.source)}`;
  }

  function renderDrafter(b) {
    const rows = b.rows;
    const models = [];
    rows.forEach((r) => { if (!models.includes(r.model)) models.push(r.model); });
    const s = [{ name: 'Code 1×', color: C.s1 }, { name: 'Code max batch', color: C.s3 }];
    return `${benchHead(b)}
      <div class="toolbar">${legend(s, true)}</div>
      ${models.map((mod) => {
        const mr = rows.filter((r) => r.model === mod);
        const max = Math.max(...mr.flatMap((r) => [r.code_1x_tps, r.code_max_batch_tps]));
        const top1 = Math.max(...mr.map((r) => r.code_1x_tps));
        return `<div class="rows__group"><span class="label">${esc(mod)}</span>
        <div class="rows" style="margin-top:0">${mr.map((r) => `<div class="hrow">
          <div><div class="hrow__metric">${esc(r.mode)}</div>
            <div class="hrow__meta"><b>${fv(r, 'vram_load_mib')} MiB load</b></div>
            <div class="hrow__note">${esc(r.note)}</div></div>
          ${hbarGroup([
            { name: 'Code 1×', short: 'code 1×', color: C.s1, value: r.code_1x_tps, display: `${fv(r, 'code_1x_tps')} tok/s`, win: r.code_1x_tps === top1 },
            { name: 'Code max batch', short: 'max batch', color: C.s3, value: r.code_max_batch_tps, display: `${fv(r, 'code_max_batch_tps')} tok/s` },
          ], max)}
        </div>`).join('')}</div></div>`;
      }).join('')}
      ${dataTable([
        { key: 'model', label: 'Model' },
        { key: 'mode', label: 'Mode', txt: true, render: (v) => esc(v) },
        { key: 'code_1x_tps', label: 'Code 1×' },
        { key: 'code_max_batch_tps', label: 'Max batch' },
        { key: 'vram_load_mib', label: 'Load MiB' },
        { key: 'note', label: 'Note', txt: true, render: (v) => esc(v) },
      ], rows)}
      ${sourceLine(b.source)}`;
  }

  function renderGPQA(b) {
    const rows = b.rows;
    const ref = rows.find((r) => /bf16/i.test(r.setting));
    return `${benchHead(b)}
      <div class="rows">${rows.map((r) => {
        const isRef = r === ref;
        const delta = ref && !isRef ? r.score_pct - ref.score_pct : null;
        const meta = [
          isRef ? '<span>reference</span>' : delta != null ? `<b>${signed(delta)} pts vs BF16</b>` : '',
          `<span>${fv(r, 'correct')} / ${fv(r, 'total')} correct</span>`,
          r.hit_cap != null ? `<span>${fv(r, 'hit_cap')} hit cap</span>` : '',
          r.median_time_s != null ? `<span>median ${fv(r, 'median_time_s')} s</span>` : '',
        ].filter(Boolean).join('');
        return `<div class="hrow">
          <div><div class="hrow__metric">${esc(r.setting)}</div><div class="hrow__meta">${meta}</div></div>
          ${hbarGroup([{ name: 'Score', short: 'score', color: isRef ? C.s3 : C.s1, fill: isRef ? `repeating-linear-gradient(135deg, ${C.s3} 0 2px, transparent 2px 5px)` : C.s1, value: r.score_pct, display: `${fv(r, 'score_pct')}%`, win: !isRef && r.score_pct === Math.max(...rows.filter((x) => x !== ref).map((x) => x.score_pct)) }], 100)}
        </div>`;
      }).join('')}</div>
      <p class="note-line">Bars on a 0–100% scale. The hatched bar is the published BF16 reference.</p>
      ${dataTable([
        { key: 'setting', label: 'Setting' },
        { key: 'score_pct', label: 'Score %' },
        { key: 'correct', label: 'Correct' },
        { key: 'total', label: 'Total' },
        { key: 'hit_cap', label: 'Hit cap' },
        { key: 'median_time_s', label: 'Median s' },
      ], rows)}
      ${sourceLine(b.source)}`;
  }

  function renderBenchBody() {
    charts.clear();
    const B = state.data.benchmarks;
    const t = BENCH_TABS.find((x) => x.id === state.benchTab) || BENCH_TABS[0];
    const b = t.key ? B[t.key] : null;
    let html;
    if (t.id === 'comparison') html = renderComparison();
    else if (t.id === 'fastest') html = renderFastest();
    else if (!b) html = '<div class="empty">Dataset missing from recipes.json.</div>';
    else if (t.id === 'context') html = renderScaling(b);
    else if (t.id === 'headroom') html = renderSplit(b);
    else if (t.id === 'versions') html = renderProgression(b);
    else if (t.id === 'radiance') html = renderRadiance(b);
    else if (t.id === 'chunk') html = renderChunk(b);
    else if (t.id === 'drafter') html = renderDrafter(b);
    else html = renderGPQA(b);
    $$('[data-btab]').forEach((x) => x.setAttribute('aria-pressed', String(x.dataset.btab === t.id)));
    const sel = $('#bench-select');
    if (sel && sel.value !== t.id) sel.value = t.id;
    const body = $('#bench-body');
    body.innerHTML = `<div class="bench">${html}</div>`;
    if (state.view === 'benchmarks') requestAnimationFrame(() => { drawCharts(body); markScrollers(); });
  }

  function initBenchmarks() {
    $('#view-benchmarks').innerHTML = `
      <h1 class="sr-only">Benchmarks</h1>
      <div class="split">
        <nav class="split__nav" aria-label="Benchmark questions">
          <div class="field split__pick"><label class="label" for="bench-select">View</label><select class="input" id="bench-select">${BENCH_TABS.map((t) => `<option value="${t.id}">${esc(t.label)}</option>`).join('')}</select></div>
          <ul class="navlist">${BENCH_TABS.map((t) => `<li><button type="button" class="navlist__btn" data-btab="${t.id}" aria-pressed="false">${esc(t.label)}</button></li>`).join('')}</ul>
        </nav>
        <div id="bench-body" class="split__main"></div>
      </div>`;
    const select = (id) => { state.benchTab = id; renderBenchBody(); };
    $('#view-benchmarks').addEventListener('click', (e) => {
      const b = e.target.closest('[data-btab]');
      if (b) { select(b.dataset.btab); return; }
      const sort = e.target.closest('[data-sort]');
      if (sort) {
        state.comparison = sort.dataset.sort;
        renderBenchBody();
        $(`[data-sort="${state.comparison}"]`).focus({preventScroll:true});
        return;
      }
      const rb = e.target.closest('[data-rankby]');
      if (rb) { state.rankBy = rb.dataset.rankby; renderBenchBody(); const again = $(`[data-rankby="${rb.dataset.rankby}"]`); if (again) again.focus({ preventScroll: true }); return; }
      const o = e.target.closest('[data-open-profile]');
      if (o) {
        state.selectedId = o.dataset.openProfile;
        location.hash = 'picker';
        renderPicker();
        host.parentElement.scrollTop = 0;
      }
    });
    $('#bench-select').addEventListener('change', (e) => select(e.target.value));
    renderBenchBody();
  }

  // ══════════════════════════════════════════════════════════════════════
  // Fixes: a runbook by symptom. Each item leads with the command to run and the fix.
  // ══════════════════════════════════════════════════════════════════════
  const SEV_RANK = { critical: 0, warning: 1, info: 2 };

  /** Commands that name the default endpoint use the server you're connected to in Activity. */
  let fixTarget = null;
  const connectedTabby = () => (live.status === 'online' ? normalizeBase(live.mode === 'direct' ? live.base : (live.col.status && live.col.status.upstream) || '') : null);
  const connectedCollector = () => (live.status === 'online' && live.mode === 'collector' ? live.base : null);
  const hostPort = (u) => String(u).replace(/^https?:\/\//, '');
  const portOf = (u) => (String(u).match(/:(\d+)$/) || [])[1];
  /** One pass over the default addresses, so a substituted address is never substituted again. */
  function fixCmd(cmd) {
    if (!cmd) return cmd;
    const tabby = fixTarget || connectedTabby();
    const col = connectedCollector();
    if (!tabby && !col) return cmd;
    return cmd.replace(/http:\/\/127\.0\.0\.1:8096|http:\/\/127\.0\.0\.1:8097|:8096\|:8097|127\.0\.0\.1:8096/g, (m) => {
      if (m === 'http://127.0.0.1:8096') return tabby || m;
      if (m === 'http://127.0.0.1:8097') return col || m;
      if (m === ':8096|:8097') return `:${portOf(tabby) || '8096'}|:${portOf(col) || '8097'}`;
      return tabby ? hostPort(tabby) : m;
    });
  }
  const STOP = new Set(['a', 'an', 'the', 'of', 'to', 'in', 'on', 'at', 'is', 'for', 'and', 'or', 'with', 'my', 'it', 'error']);
  /** Words from a query or pasted error; addresses and ports are dropped, punctuation splits words. */
  function qWords(q) {
    return q.toLowerCase().replace(/\b\d{1,3}(\.\d{1,3}){3}(:\d+)?\b/g, ' ').replace(/https?:\/\/\S+/g, ' ').split(/[^a-z0-9_/.]+/).map((w) => w.replace(/^[./]+|[./]+$/g, '')).filter((w) => w && !STOP.has(w));
  }

  function renderFixes() {
    const ts = state.data.troubleshooting;
    const groups = ts.groups;
    if (!state.fixGroup || !groups.some((g) => g.id === state.fixGroup)) state.fixGroup = groups[0].id;
    // WSL2 items matter when the browser runs on Windows; elsewhere native-Linux causes come first.
    const onWindows = /Windows/i.test(navigator.userAgent || '');
    const wslLast = (c) => (state.fixGroup !== 'wsl2' && !onWindows && c.groups.includes('wsl2') ? 1 : 0);
    const q = (state.fixQuery || '').trim().toLowerCase();
    const hay = (c) => [c.title, c.symptom, c.cause, c.fix, c.command, c.keywords || ''].join(' ').toLowerCase();
    const words = q ? qWords(q) : [];
    const squash = (x) => x.replace(/[^a-z0-9]+/g, '');
    const score = (c) => {
      const h = hay(c);
      const hs = squash(h);
      let n = words.filter((w) => h.includes(w)).length;
      if (words.length > 1 && hs.includes(squash(words.join('')))) n += words.length;
      return n;
    };
    const need = Math.max(1, Math.ceil(words.length / 2));
    const sc = new Map(q ? ts.checks.map((c) => [c.id, score(c)]) : []);
    const list = (q ? ts.checks.filter((c) => words.length && sc.get(c.id) >= need) : ts.checks.filter((c) => c.groups.includes(state.fixGroup)))
      .sort((a, b) => (q ? (sc.get(b.id) - sc.get(a.id)) : 0) || wslLast(a) - wslLast(b) || (SEV_RANK[a.severity] ?? 3) - (SEV_RANK[b.severity] ?? 3));
    if (list.length && !list.some((c) => state.fixOpen.has(c.id))) state.fixOpen.add(list[0].id);
    $$('[data-fixgroup]').forEach((b) => b.classList.toggle('is-muted', !!q));
    const pick = $('#fx-pick');
    if (pick) pick.classList.toggle('is-muted', !!q);
    const warn = live.status === 'online' && live.mode === 'collector' && live.col.health && Array.isArray(live.col.health.warnings) ? live.col.health.warnings : [];
    const wEl = $('#fx-live');
    wEl.hidden = !warn.length;
    wEl.innerHTML = warn.length ? `<p><b>Your server reports:</b></p><ul class="notes">${warn.map((x) => `<li>${esc(x)}</li>`).join('')}</ul>` : '';
    $$('[data-fixgroup]').forEach((b) => b.setAttribute('aria-pressed', String(!q && b.dataset.fixgroup === state.fixGroup)));
    const sel = $('#fx-pick');
    if (sel && sel.value !== state.fixGroup) sel.value = state.fixGroup;
    const pasted = q.match(/(https?:\/\/)?\b(localhost|\d{1,3}(?:\.\d{1,3}){3}):(\d{2,5})\b/);
    fixTarget = pasted ? `${pasted[1] || 'http://'}${pasted[2]}:${pasted[3]}` : null;
    const where = pasted ? hostPort(fixTarget) : '';
    const tab = connectedTabby();
    const colB = connectedCollector();
    let note = '';
    if (pasted && list.length) {
      if (colB && hostPort(colB) === where) note = ` Commands check ${where} from your error: the collector Activity is connected to (it forwards to ${hostPort(tab || '')}).`;
      else if (tab && hostPort(tab) === where) note = ` Commands check ${where} from your error: the server Activity is connected to.`;
      else if (tab || colB) note = ` Commands check ${where} from your error. Activity is connected to ${colB ? `the collector at ${hostPort(colB)} (TabbyAPI at ${hostPort(tab || '')})` : hostPort(tab)}, so the harness may be using the wrong address.`;
      else note = ` Commands check ${where} from your error.`;
    }
    $('#fx-count').textContent = q ? `${list.length} match${list.length === 1 ? '' : 'es'} in all checks.${note}` : '';
    $('#fx-list').innerHTML = (list.length ? '' : '<li class="fx-item fx-item--empty">No check matches. Try fewer words, or run the report script above. <button type="button" class="link-btn" data-clear-search>Clear search</button></li>') + list.map((c) => `<li class="fx-item">
        <details data-fix="${esc(c.id)}"${state.fixOpen.has(c.id) ? ' open' : ''}>
          <summary><span class="sev sev--${esc(c.severity)}" title="${esc(c.severity)}"><span class="sr-only">${esc(c.severity)}: </span></span><span class="fx-item__title">${esc(c.title)}</span>${c.groups.includes('wsl2') && state.fixGroup !== 'wsl2' ? '<span class="tag">WSL2</span>' : ''}</summary>
          <div class="fx-item__body">
            <p class="fx-item__seen">${inlineCode(c.symptom)}</p>
            <h4 class="sub">Check</h4>
            ${cmdInline(fixCmd(c.command))}
            ${c.expect ? `<p class="fx-item__expect"><span>Expected:</span> ${inlineCode(fixCmd(c.expect))}</p>` : ''}
            <h4 class="sub">Fix</h4>
            <p>${inlineCode(c.fix)}</p>
            <h4 class="sub">Why</h4>
            <p class="fx-item__why">${inlineCode(c.cause)}</p>
          </div>
        </details>
      </li>`).join('');
  }

  function initFixes() {
    const ts = state.data.troubleshooting;
    const count = (g) => ts.checks.filter((c) => c.groups.includes(g)).length;
    $('#view-troubleshoot').innerHTML = `
      <h1 class="sr-only">Fixes</h1>
      <div class="runbar">
        <p>Run the report first. It checks everything below on your machine and prints what it finds.</p>
        ${cmdInline(ts.triage_cmd)}
      </div>
      <div class="split">
        <nav class="split__nav" aria-label="Symptoms">
          <div class="field split__pick"><label class="label" for="fx-pick">What's wrong?</label><select class="input" id="fx-pick">${ts.groups.map((g) => `<option value="${esc(g.id)}">${esc(g.label)}</option>`).join('')}</select></div>
          <ul class="navlist">${ts.groups.map((g) => `<li><button type="button" class="navlist__btn" data-fixgroup="${esc(g.id)}" aria-pressed="false">${esc(g.label)}<span>${count(g.id)}</span></button></li>`).join('')}</ul>
        </nav>
        <div class="split__main">
          <div class="callout callout--warn fx-live" id="fx-live" hidden></div>
          <div class="fx-search"><label class="sr-only" for="fx-q">Search all checks</label><input class="input" id="fx-q" type="search" placeholder="Search all checks: 401, VRAM, slow, WSL…" autocomplete="off"><span class="field__hint" id="fx-count"></span></div>
          <ol class="fx-list" id="fx-list"></ol>
        </div>
      </div>`;
    $('#view-troubleshoot').addEventListener('click', (e) => {
      const b = e.target.closest('[data-fixgroup]');
      if (b) { state.fixGroup = b.dataset.fixgroup; state.fixQuery = ''; $('#fx-q').value = ''; renderFixes(); }
    });
    $('#fx-pick').addEventListener('change', (e) => { state.fixGroup = e.target.value; state.fixQuery = ''; $('#fx-q').value = ''; renderFixes(); });
    $('#fx-q').addEventListener('input', (e) => { state.fixQuery = e.target.value; renderFixes(); });
    $('#fx-list').addEventListener('click', (e) => {
      if (!e.target.closest('[data-clear-search]')) return;
      state.fixQuery = ''; $('#fx-q').value = ''; renderFixes(); $('#fx-q').focus();
    });
    $('#fx-list').addEventListener('toggle', (e) => {
      const d = e.target;
      if (!d.matches || !d.matches('details[data-fix]')) return;
      if (d.open) state.fixOpen.add(d.dataset.fix); else state.fixOpen.delete(d.dataset.fix);
    }, true);
    renderFixes();
  }

  function normalizeBase(raw) {
    let s = String(raw || '').trim();
    if (!s) return null;
    if (!/^[a-z][a-z0-9+.-]*:\/\//i.test(s)) s = `http://${s}`;
    let u;
    try { u = new URL(s); } catch { return null; }
    if (u.protocol !== 'http:' && u.protocol !== 'https:') return null;
    const path = u.pathname.replace(/\/+$/, '').replace(/\/v1$/, '');
    // Plain URL characters only: the base is pasted into shell, YAML, TOML and code snippets.
    if (!/^[A-Za-z0-9._~/-]*$/.test(path) || !/^[A-Za-z0-9.:[\]-]+$/.test(u.host)) return null;
    return `${u.protocol}//${u.host}${path}`;
  }
  const apiBase = (base) => `${base}/v1`;
  const authHeaders = (key = live.key) => (key ? { Authorization: `Bearer ${key}` } : {});

  function servingFamilies() { return (state.data.serving && state.data.serving.families) || {}; }
  function familyOfModel(id) {
    const fams = servingFamilies();
    return Object.keys(fams).find((k) => fams[k].served_model === id) || null;
  }
  /** Profiles this server could be running. Several can match: the CPU split and desktop budget are not reported. */
  function profileForCard(card) {
    if (!card) return [];
    const fam = familyOfModel(card.id);
    if (!fam) return [];
    const msl = card.parameters && card.parameters.max_seq_len;
    return state.data.profiles.filter((p) => p.family === fam && p.max_seq_len === msl);
  }

  /**
   * RDNA4 Lab only accepts a probe with the token of a page it opened, which that page keeps in this tab's
   * sessionStorage (ui/api.js). Sent to the companion's own /api/ and nowhere else.
   */
  function companionHeaders(base, path) {
    if (standalone || demo || base !== location.origin || !path.startsWith('/api/')) return {};
    try { const t = sessionStorage.getItem('exl3:session'); return t ? { 'X-EXL3-Token': t } : {}; } catch { return {}; }
  }
  async function apiFetch(path, opts = {}) {
    const ctrl = new AbortController();
    const t = setTimeout(() => ctrl.abort(), opts.timeout || PROBE_TIMEOUT_MS);
    const outer = opts.signal;
    const relay = () => ctrl.abort();
    if (outer) { if (outer.aborted) ctrl.abort(); else outer.addEventListener('abort', relay, { once: true }); }
    const t0 = performance.now();
    const companion = companionHeaders(opts.base || live.base, path);
    try {
      const res = await fetch(`${opts.base || live.base}${path}`, {
        method: opts.method || 'GET',
        headers: { ...(opts.auth === false ? {} : authHeaders('key' in opts ? opts.key : live.key)), ...(opts.body ? { 'Content-Type': 'application/json' } : {}), ...companion },
        body: opts.body ? JSON.stringify(opts.body) : undefined,
        signal: ctrl.signal,
        cache: 'no-store',
        redirect: companion['X-EXL3-Token'] ? 'error' : 'follow',  // a redirect could carry the token elsewhere
      });
      const ms = performance.now() - t0;
      let json = null;
      try { json = await res.json(); } catch { json = null; }
      return { ok: res.ok, status: res.status, json, ms, headers: res.headers };
    } catch (err) {
      return { ok: false, status: 0, json: null, ms: performance.now() - t0, error: outer && outer.aborted ? 'stopped' : err && err.name === 'AbortError' ? 'timeout' : 'network' };
    } finally {
      clearTimeout(t);
      if (outer) outer.removeEventListener('abort', relay);
    }
  }
  /** TabbyAPI errors come back as { error: { message } } or FastAPI's { detail }. */
  function errText(r) {
    const j = r.json;
    const m = j && ((j.error && (j.error.message || j.error)) || j.detail || j.message);
    return typeof m === 'string' ? m : r.status ? `HTTP ${r.status}` : r.error === 'timeout' ? 'timed out' : 'no response';
  }


  /** Read an SSE ReadableStream, invoking onData(payload) per event (return true to stop early) and optional onBatch(). */
  async function readSse(body, onData, onBatch) {
    const reader = body.getReader();
    const dec = new TextDecoder();
    let buf = '';
    for (;;) {
      const { value, done } = await reader.read();
      if (done) break;
      buf += dec.decode(value, { stream: true });
      let idx;
      let stop = false;
      while ((idx = buf.search(/\r?\n\r?\n/)) >= 0) {
        const block = buf.slice(0, idx);
        buf = buf.slice(idx).replace(/^\r?\n\r?\n/, '');
        const data = block.split(/\r?\n/).filter((l) => l.startsWith('data:')).map((l) => l.slice(5).replace(/^ /, '')).join('\n');
        if (data && onData(data)) { stop = true; break; }
      }
      if (onBatch) onBatch();
      if (stop) { try { await reader.cancel(); } catch { /* already closed */ } break; }
    }
  }

  // ── Streaming chat completion (SSE) ──────────────────────────────────────
  /**
   * POST /v1/chat/completions with stream:true and include_usage. Calls onEvent after every chunk.
   * Returns { text, reasoning, toolCalls, usage, finish, t0, tFirst, tLast, chunks, error }.
   */
  async function streamChat(body, signal, onEvent, base = live.base, key = live.key) {
    const out = { done: false, text: '', reasoning: '', toolCalls: [], usage: null, timings: null, finish: null, t0: performance.now(), tFirst: null, tLast: null, chunks: 0, error: null };
    let res;
    try {
      res = await fetch(`${apiBase(base)}/chat/completions`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', Accept: 'text/event-stream', ...authHeaders(key) },
        body: JSON.stringify({ ...body, stream: true, stream_options: { include_usage: true } }),
        signal,
        cache: 'no-store',
      });
    } catch (err) {
      out.error = err && err.name === 'AbortError' ? 'stopped' : 'no response (server down, or the browser blocked the request)';
      return out;
    }
    if (res.ok && !/^text\/event-stream\s*(;|$)/i.test(res.headers.get('content-type') || '')) {
      out.error = `expected an event stream, got ${res.headers.get('content-type') || 'no content type'}`;
      try { await res.body.cancel(); } catch { /* nothing to cancel */ }
      return out;
    }
    if (!res.ok || !res.body) {
      let j = null;
      try { j = await res.json(); } catch { j = null; }
      out.error = errText({ status: res.status, json: j });
      return out;
    }
    const handle = (data) => {
      if (data === '[DONE]') { out.done = true; return true; }
      let j;
      try { j = JSON.parse(data); } catch { out.error = `malformed stream data: ${data.slice(0, 60)}`; return true; }
      if (j.error) { out.error = typeof j.error === 'string' ? j.error : j.error.message || 'server error'; return true; }
      if (j.usage) out.usage = j.usage;
      if (j.timings) out.timings = j.timings;
      (j.choices || []).forEach((c) => {
        const d = c.delta || {};
        let got = false;
        if (typeof d.content === 'string' && d.content) { out.text += d.content; got = true; }
        const r = d.reasoning_content != null ? d.reasoning_content : d.reasoning;
        if (typeof r === 'string' && r) { out.reasoning += r; got = true; }
        if (Array.isArray(d.tool_calls)) {
          d.tool_calls.forEach((tc, k) => {
            const i = Number.isInteger(tc.index) ? tc.index : k;
            const cur = out.toolCalls[i] || (out.toolCalls[i] = { id: '', name: '', arguments: '' });
            if (tc.id) cur.id = tc.id;
            if (tc.function) {
              if (tc.function.name) cur.name += tc.function.name;
              if (typeof tc.function.arguments === 'string') cur.arguments += tc.function.arguments;
              else if (tc.function.arguments && typeof tc.function.arguments === 'object') cur.arguments += JSON.stringify(tc.function.arguments);
            }
          });
          got = true;
        }
        if (c.finish_reason) out.finish = c.finish_reason;
        if (got) {
          const now = performance.now();
          if (out.tFirst == null) out.tFirst = now;
          out.tLast = now;
          out.chunks += 1;
        }
      });
      return false;
    };
    try {
      await readSse(res.body, handle, () => onEvent(out));
    } catch (err) {
      out.error = err && err.name === 'AbortError' ? 'stopped' : 'stream interrupted';
    }
    if (!out.error && !out.done) out.error = 'stream ended before [DONE]';
    onEvent(out);
    return out;
  }

  /**
   * Speeds for one run. TabbyAPI reports its own decode and prefill rates (timings.predicted_per_second /
   * prompt_per_second, or usage.*_tokens_per_sec, which can be the string "Indeterminate"); those win. Without
   * them, decode is counted from the stream (first token excluded) and prefill is prompt tokens ÷ TTFT.
   */
  function runMetrics(r) {
    const usage = r.usage || {};
    const tm = r.timings || {};
    const pos = (v) => (typeof v === 'number' && Number.isFinite(v) && v > 0 ? v : null);
    const n = Number.isFinite(usage.completion_tokens) ? usage.completion_tokens : null;
    const est = n == null;
    const tokens = est ? r.chunks : n;
    const ttft = r.tFirst != null ? r.tFirst - r.t0 : null;
    const span = r.tFirst != null && r.tLast != null ? r.tLast - r.tFirst : 0;
    const pt = Number.isFinite(usage.prompt_tokens) ? usage.prompt_tokens : null;
    const cached = usage.prompt_tokens_details && Number.isFinite(usage.prompt_tokens_details.cached_tokens) ? usage.prompt_tokens_details.cached_tokens : null;
    const srvDecode = pos(tm.predicted_per_second) || pos(usage.completion_tokens_per_sec);
    const srvPrefill = pos(tm.prompt_per_second) || pos(usage.prompt_tokens_per_sec);
    const clientDecode = tokens > 1 && span > 0 ? (tokens - 1) / (span / 1000) : null;
    const decode = srvDecode || clientDecode;
    const uncached = Number.isFinite(tm.prompt_n) ? tm.prompt_n : pt != null ? pt - (cached || 0) : null;
    const prefill = srvPrefill || (uncached > 0 && ttft ? uncached / (ttft / 1000) : null);
    const cd = usage.completion_tokens_details || {};
    const acc = Number.isFinite(cd.accepted_prediction_tokens) ? cd.accepted_prediction_tokens : Number.isFinite(tm.draft_n_accepted) ? tm.draft_n_accepted : null;
    const drafted = Number.isFinite(tm.draft_n) ? tm.draft_n : acc != null && Number.isFinite(cd.rejected_prediction_tokens) ? acc + cd.rejected_prediction_tokens : null;
    return {
      tokens, est, ttft, decode, prefill, promptTokens: pt, cached, accepted: acc, drafted,
    };
  }

  const WEATHER_TOOL = {
    type: 'function',
    function: {
      name: 'get_weather',
      description: 'Get the current weather for a city.',
      parameters: { type: 'object', properties: { city: { type: 'string', description: 'City name' }, unit: { type: 'string', enum: ['celsius', 'fahrenheit'] } }, required: ['city'] },
    },
  };
  const PROBES = {
    code: { label: 'Code', max: 512, body: { temperature: 0, messages: [{ role: 'user', content: 'Write a Python LRU cache class with O(1) get and put, type hints and a one-line docstring. Reply with code only.' }] } },
    prose: { label: 'Prose', max: 600, body: { temperature: 0.7, top_p: 0.9, messages: [{ role: 'user', content: 'Write a 350-word short story about a lighthouse keeper who realises the light has been signalling to someone.' }] } },
    tool: { label: 'Tool call', max: 400, body: { temperature: 0, tools: [WEATHER_TOOL], tool_choice: 'auto', messages: [{ role: 'user', content: 'What is the weather in Tokyo right now? Use the tool.' }] } },
  };

  /** Valid when the model called get_weather with JSON arguments that name a city. */
  function checkToolCall(r) {
    const c = r.toolCalls.find(Boolean);
    if (!c) return { ok: false, why: r.text ? 'answered in text instead of calling the tool' : 'no tool call in the stream' };
    if (c.name !== 'get_weather') return { ok: false, why: `called ${c.name || 'an unnamed function'}` };
    let args;
    try { args = JSON.parse(c.arguments || '{}'); } catch { return { ok: false, why: `arguments are not valid JSON: ${c.arguments.slice(0, 80)}` }; }
    if (!args || typeof args.city !== 'string' || !args.city.trim()) return { ok: false, why: 'arguments have no city' };
    if (r.finish !== 'tool_calls') return { ok: false, why: `finish_reason is ${r.finish || 'missing'}, expected tool_calls` };
    return { ok: true, call: `get_weather(${JSON.stringify(args)})` };
  }




  function download(name, text, type = 'application/json') {
    const url = URL.createObjectURL(new Blob([text], { type }));
    const a = document.createElement('a');
    a.href = url;
    a.download = name;
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  }

  // ══════════════════════════════════════════════════════════════════════
  // Live: an operator console for the reader's own server.
  // Two sources, one data model (request records + aligned time series):
  //   collector  serve/tabby_telemetry.py (/api/*): every request from every harness, GPU sysfs telemetry, history.
  //   direct     bare TabbyAPI: /v1/status polling (server-wide counters) and probes run from this page.
  // ══════════════════════════════════════════════════════════════════════
  const LS_CONN = 'exl3-rdna4:live-conn:v2';
  const LS_KEY = 'exl3-rdna4:live-key:v1';
  const SS_KEY = 'exl3-rdna4:live-key';
  const LS_PROBES = 'exl3-rdna4:probe-log:v1';
  const POLL_MS = 10000;
  const PROBE_TIMEOUT_MS = 5000;
  const STATUS_MS = 2000;
  const COLLECTOR_MS = 3000;
  const WINDOWS = [
    { id: '5m', label: '5 min', ms: 5 * 60e3, step: '5s' },
    { id: '15m', label: '15 min', ms: 15 * 60e3, step: '10s' },
    { id: '1h', label: '1 hour', ms: 60 * 60e3, step: '30s' },
    { id: '24h', label: '24 hours', ms: 24 * 60 * 60e3, step: '10m' },
  ];

  const live = {
    base: '', key: '', remember: false, auto: false,
    status: 'idle', detail: '', mode: 'direct', latencyMs: null,
    card: null, radiance: false, draftId: null, gen: 0, pollT: 0, loopT: 0, editing: false,
    window: '15m', filters: { model: '', client: '', status: '', run_id: '' }, openRows: new Set(),
    col: { status: null, health: null, summary: null, logs: [], series: null, gpu: null, es: null },
    dir: { samples: [], prev: null, srv: null },
    probes: [], run: null,
  };

  const fmt0 = (v) => (v == null || !Number.isFinite(v) ? '—' : Math.round(v).toLocaleString('en-US'));
  const fmt1 = (v) => (v == null || !Number.isFinite(v) ? '—' : v.toLocaleString('en-US', { minimumFractionDigits: 1, maximumFractionDigits: 1 }));
  const fmtK = (v) => (v == null || !Number.isFinite(v) ? '—' : Math.abs(v) >= 1e6 ? `${(v / 1e6).toFixed(2)}M` : Math.abs(v) >= 1e4 ? `${(v / 1e3).toFixed(1)}k` : fmt0(v));
  const fmtMs = (v) => (v == null || !Number.isFinite(v) ? '—' : v >= 1e4 ? `${fmt1(v / 1000)} s` : `${fmt0(v)} ms`);
  const fmtTime = (ts) => { const d = new Date(ts); return Number.isNaN(d.getTime()) ? '—' : d.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit', hour12: false }); };
  const fmtAxis = (ts, span) => { const d = new Date(ts); return span > 12 * 3600e3 ? `${d.toLocaleDateString([], { month: 'short', day: 'numeric' })} ${d.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', hour12: false })}` : fmtTime(ts); };
  const pctl = (arr, p) => { const a = arr.filter((x) => Number.isFinite(x)).sort((x, y) => x - y); if (!a.length) return null; const i = Math.min(a.length - 1, Math.max(0, Math.ceil((p / 100) * a.length) - 1)); return a[i]; };
  const win = () => WINDOWS.find((w) => w.id === live.window) || WINDOWS[1];

  const companionOrigin = managed ? baseURL.slice(0, -3) : null;
  function collectorRoot() {
    if (live.mode === 'collector' && (live.status === 'online' || live.col.status)) return live.base;
    return companionOrigin || 'http://127.0.0.1:8097';
  }
  function loadConn() {
    // Served by RDNA4 Lab (serve/controller.py), which is also the collector
    if (managed) {
      live.base = baseURL.slice(0, -3);
      live.window = '1h';
      live.mode = 'collector';
      live.status = 'online';
      return;
    }
    const c = storageGet(LS_CONN, null);
    const def = normalizeBase(state.data.serving && state.data.serving.api_base_default) || 'http://127.0.0.1:8096';
    live.base = (c && typeof c.base === 'string' && normalizeBase(c.base)) || def;
    live.remember = !!(c && c.remember === true);
    live.auto = !!(c && c.auto === true);
    if (c && WINDOWS.some((w) => w.id === c.window)) live.window = c.window;
    try { live.key = (live.remember ? localStorage.getItem(LS_KEY) : sessionStorage.getItem(SS_KEY)) || ''; } catch { live.key = ''; }
    live.keyFor = c && typeof c.keyFor === 'string' ? c.keyFor : live.base;
    if (live.keyFor !== live.base) live.key = '';
    const p = storageGet(LS_PROBES, []);
    live.probes = Array.isArray(p) ? p.filter((r) => r && typeof r === 'object' && typeof r.ts === 'string').slice(0, 500) : [];
  }
  function saveConn() {
    if (managed) return;
    if (live.key) live.keyFor = live.base;
    storageSet(LS_CONN, { base: live.base, remember: live.remember, auto: live.auto, window: live.window, keyFor: live.keyFor });
    try {
      if (live.remember && live.key) { localStorage.setItem(LS_KEY, live.key); sessionStorage.removeItem(SS_KEY); }
      else { localStorage.removeItem(LS_KEY); if (live.key) sessionStorage.setItem(SS_KEY, live.key); else sessionStorage.removeItem(SS_KEY); }
    } catch { /* storage disabled */ }
  }

  // The Radiance health response names the resident model. Companion masks the
  // model list behind its stable alias, so retain the real ID from health.
  function radianceCard(health, list) {
    if (!health.ok || !list.ok || !Array.isArray(list.json?.data)) return null;
    const ready = Object.keys(health.json.models).filter((id) => health.json.models[id] === 'resident');
    if (ready.length !== 1) return null;
    const [id] = ready;
    const card = list.json.data.find((m) => m?.id === id && m.state === 'resident')
      || list.json.data.find((m) => m?.id === 'exl3-local' && m.owned_by === 'exl3');
    return card ? { id, parameters: { max_seq_len: card.max_model_len } } : null;
  }

  // ── Connection ───────────────────────────────────────────────────────────
  async function probeServer({ quiet = false } = {}) {
    if (!live.base) return;
    const gen = quiet ? live.gen : ++live.gen;
    const stale = () => gen !== live.gen;
    if (!quiet) setConn('checking', '');
    // The collector marks everything it proxies with X-EXL3-Collector, so /health tells the two apart.
    const h = await apiFetch('/health', { auth: false });
    if (stale()) return;
    const viaCollector = !!(h.headers && h.headers.get('x-exl3-collector')) || (h.status === 502 && h.json && h.json.error && /upstream/i.test(String(h.json.error.message || '')));
    live.mode = viaCollector ? 'collector' : 'direct';
    if (viaCollector) {
      const st = await apiFetch('/api/status', { auth: false });
      if (stale()) return;
      live.col.status = st.ok ? st.json : live.col.status;
    }
    if (h.status === 502 && viaCollector) { setConn('offline', `The collector is up, but the model server${live.col.status ? ` at ${live.col.status.upstream}` : ''} is not answering.`); return; }
    if (!h.status) {
      setConn('offline', live.mode === 'collector' ? `The collector is up, but the model server at ${live.col.status.upstream} is not answering.` : h.error === 'timeout' ? `${live.base} did not answer within ${PROBE_TIMEOUT_MS / 1000} s.` : `Nothing answered at ${live.base}.`);
      return;
    }
    live.latencyMs = h.ms;
    const rad = !!h.json?.models;
    const m = await apiFetch(rad ? '/v1/models' : '/v1/model');
    if (stale()) return;
    if (live.radiance !== rad) {
      live.radiance = rad;
      live.dir = { samples: [], prev: null, srv: null };
      live.draftId = null;
      live.pendingLoad = null;
      $('#lm-model').hidden = true;
      $('#lm-model-btn').setAttribute('aria-expanded', 'false');
      $('#lm-admin').value = '';
    }
    if (m.status === 401 || m.status === 403) { live.card = null; setConn('auth', live.key ? 'The server rejected this API key.' : 'The server wants an API key.'); return; }
    if (rad) {
      live.card = radianceCard(h, m);
      setConn('online', live.card ? '' : 'No resident Radiance model found.');
      return;
    }
    if (!m.ok) { live.card = null; setConn('online', m.status === 503 ? 'No model is loaded.' : `GET /v1/model failed (${errText(m)}).`); return; }
    live.card = m.json;
    const draft = await apiFetch('/v1/model/draft/list');
    if (stale()) return;
    live.draftId = draft.ok && draft.json && Array.isArray(draft.json.data) && draft.json.data.length === 1 ? draft.json.data[0].id : null;
    setConn('online', '');
  }

  function setConn(status, detail) {
    live.status = status;
    live.detail = detail || '';
    if ((status === 'online' || status === 'auth') && !live.auto) { live.auto = true; saveConn(); }
    clearTimeout(live.pollT);
    clearTimeout(live.loopT);
    if (status === 'online') { schedulePoll(); startLoop(); } else stopStream();
    renderConnStrip();
    renderLiveFrame();
    if (state.view === 'setup') renderSetup();
  }
  function schedulePoll() {
    clearTimeout(live.pollT);
    live.pollT = setTimeout(() => {
      if (live.status !== 'online') return;
      if (document.hidden || live.run) { schedulePoll(); return; }
      probeServer({ quiet: true });
    }, POLL_MS);
  }
  document.addEventListener('visibilitychange', () => { if (!document.hidden && live.status === 'online') { if (standalone) probeServer({ quiet: true }); startLoop(); } });

  const CONN_TEXT = { idle: 'Not connected', checking: 'Connecting', online: 'Connected', auth: 'Key needed', offline: 'Offline' };
  function connDot(status) {
    const cls = status === 'online' ? 'ok' : status === 'auth' ? 'warn' : status === 'offline' ? 'bad' : 'idle';
    return `<i class="ldot ldot--${cls}" aria-hidden="true"></i>`;
  }
  function renderConnStrip() {
    const el = $('#conn-strip');
    if (!el) return;
    const model = live.status === 'online' && live.card ? splitName(live.card.id.replace(/-EXL3.*$/i, ''))[0] : CONN_TEXT[live.status];
    el.innerHTML = `${connDot(live.status)}<span>${esc(model)}</span>`;
    el.title = live.status === 'online' ? `${live.base}${live.mode === 'collector' ? ' (collector)' : ''}, ${Math.round(live.latencyMs || 0)} ms` : CONN_TEXT[live.status];
  }

  // ── Data loops ───────────────────────────────────────────────────────────
  function startLoop() {
    clearTimeout(live.loopT);
    if (live.status !== 'online' || document.hidden || state.view !== 'live') return;
    if (live.mode === 'collector') { if (standalone) openStream(); collectorTick(); } else if (!live.radiance) directTick();
  }
  function onLiveShown() {
    renderLiveFrame();
    startLoop();
    if (live.pendingLoad && live.status === 'online' && !live.radiance) {
      if ($('#lm-model').hidden) $('#lm-model-btn').click();
      else { $('#lm-load-profile').value = live.pendingLoad; live.pendingLoad = null; renderModelPanel(); }
      $('#lm-model').scrollIntoView({ block: 'nearest' });
    }
  }

  async function directTick() {
    const gen = live.gen;
    const r = await apiFetch('/v1/status');
    if (gen !== live.gen || live.status !== 'online' || live.radiance) return;
    if (r.ok && r.json) {
      const d = r.json;
      const now = Date.now();
      const prev = live.dir.prev;
      const jobs = Array.isArray(d.jobs) ? d.jobs.filter((j) => j && typeof j === 'object') : [];
      const cache = d.cache && typeof d.cache === 'object' ? d.cache : {};
      let tps = null;
      if (prev && Number.isFinite(d.generated_tokens) && d.generated_tokens >= prev.generated_tokens) tps = (d.generated_tokens - prev.generated_tokens) / ((now - prev.t) / 1000);
      live.dir.samples.push({ t: now, gen_tps: tps, concurrency: jobs.length, kv_used: Number.isFinite(cache.used_tokens) ? cache.used_tokens : null });
      const cut = now - 24 * 3600e3;
      while (live.dir.samples.length && live.dir.samples[0].t < cut) live.dir.samples.shift();
      live.dir.prev = { t: now, generated_tokens: d.generated_tokens };
      live.dir.srv = { ...d, jobs, recent: Array.isArray(d.recent) ? d.recent.filter((j) => j && typeof j === 'object') : [], cache };
    } else if (r.status === 404) live.dir.srv = { missing: true };
    renderLiveData();
    if (state.view === 'live' && !document.hidden) live.loopT = setTimeout(startLoop, STATUS_MS);
  }

  // The offline demo uses the same chart, filter and log renderers, without contacting a server.
  let demoModel;
  function renderDemoActivity() {
    const data = session.bar;
    if (data.model) demoModel = data.model;
    const now = Date.now();
    const hour = data.hour;
    // Each bar represents two requests except for the oldest. Split its exact token
    // total so the selected time range and the inspector always agree.
    let remaining = hour?.read || 0;
    const logs = Array.from({length:hour?.requests || 0}, (_,i) => {
      const bucket = hour.buckets[11 - Math.floor(i/2)];
      const total = i === hour.requests-1 ? bucket : Math.floor((bucket + i%2) / 2);
      const input = i === hour.requests-1 ? remaining : Math.round(total * hour.read / hour.tokens);
      remaining -= input;
      const output = total - input;
      const speed = demoModel?.modes[session.active?.mode]?.speed_tps || 126;
      return {
        ts:new Date(now - (i*150 + 12)*1000).toISOString(), id:'demo-' + i,
        client:['OpenCode','T3 Code','Open WebUI'][i%3], model:demoModel?.name || 'exl3-local',
        run_id:'demo-' + (1 + i%2), status:200, finish_reason:'stop', prompt_tokens:input, completion_tokens:output,
        cached_tokens:i%4 ? Math.round(input*.76) : 0, ttft_ms:210 + (i*71)%900,
        decode_tps:Math.round(speed * (.88 + (i%5)*.03)), duration_ms:Math.round(1000*output/speed + 500),
        prefill_tps:880 + (i*193)%1040, draft_total:output, draft_accepted:Math.round(output*.68)
      };
    }).filter(r => now - Date.parse(r.ts) < win().ms && Object.entries(scopeParams()).every(([k,v]) =>
      k === 'status' ? v === 'ok' : r[k] === v));
    const chronological = [...logs].reverse();
    const series = {t:chronological.map(r => Date.parse(r.ts))};
    for (const k of ['gen_tps','prefill_tps','ttft_ms','completion_tokens']) series[k] = chronological.map(r => r[k === 'gen_tps' ? 'decode_tps' : k]);
    Object.assign(series, {
      concurrency:logs.map((_,i) => 1 + (i%4 === 0)), kv_used:logs.map((_,i) => 1000 + i*2170),
      vram_used_mib:logs.map((_,i) => 14450 + i*15), busy_pct:logs.map((_,i) => 60 + (i*13)%41),
      temp_junction_c:logs.map((_,i) => 70 + (i*3)%9), power_w:logs.map((_,i) => 152 + (i*41)%80)
    });
    Object.assign(live.col, {status:{gpu:{available:true}}, logs, series,
      summary:{...summaryFromRecords(logs),
        gpu:logs.length ? {vram_used_mib:{peak:14790},temp_junction_c:{peak:78},power_w:{peak:231}} : null,
        by_model:groupBy(logs,'model'), by_client:groupBy(logs,'client')}});
    renderLiveData();
  }

  let sample = 0;
  async function collectorTick() {
    if (state.view !== 'live') return;
    const ticket = ++sample;
    const gen = live.gen;
    if (demo) { renderDemoActivity(); return; }
    const w = win();
    const scope = scopeParams();
    const q = new URLSearchParams({ window: w.id, ...scope });
    const lq = new URLSearchParams({ limit: '500', since: new Date(Date.now() - w.ms).toISOString(), ...scope, ...(live.filters.status ? { status: live.filters.status } : {}) });
    const [sum, logs, ser, hl, status] = await Promise.all([
      apiFetch(`/api/metrics/summary?${q}`, { auth: false }),
      apiFetch(`/api/logs?${lq}`, { auth: false }),
      apiFetch(`/api/metrics/series?${new URLSearchParams({ window: w.id, step: w.step, ...scope })}`, { auth: false }),
      apiFetch('/api/health'),
      managed && apiFetch('/api/status'),
    ]);
    if (ticket !== sample || gen !== live.gen || live.status !== 'online' || state.view !== 'live') return;
    if (status?.ok) live.col.status = status.json;
    const missing = [sum, logs, ser].some(r => !r.ok);
    $('#metrics-error').hidden = !missing;
    if (missing) {
      live.col.summary = live.col.series = null;
      live.col.logs = [];
    }
    if (sum.ok) live.col.summary = sum.json;
    if (logs.ok && logs.json) live.col.logs = Array.isArray(logs.json.requests) ? logs.json.requests : Array.isArray(logs.json.logs) ? logs.json.logs : Array.isArray(logs.json) ? logs.json : [];
    if (ser.ok) live.col.series = ser.json;
    if (hl.ok) live.col.health = hl.json;
    renderLiveData();
    if (state.view === 'live' && !document.hidden) live.loopT = setTimeout(startLoop, COLLECTOR_MS);
  }

  function scopeParams() {
    const o = {};
    ['model', 'client', 'run_id', 'status'].forEach((k) => { if (live.filters[k]) o[k] = live.filters[k]; });
    return o;
  }
  function filtered() { return Object.values(live.filters).some(Boolean); }

  // The collector pushes finished requests and GPU samples; a push just pulls the next tick forward.
  function openStream() {
    if (live.col.es || typeof EventSource !== 'function') return;
    const es = new EventSource(`${live.base}/api/stream`);
    live.col.es = es;
    let pending = 0;
    const soon = () => { if (pending) return; pending = setTimeout(() => { pending = 0; if (live.status === 'online' && state.view === 'live') { clearTimeout(live.loopT); collectorTick(); } }, 250); };
    es.addEventListener('request', soon);
    es.addEventListener('gpu', (e) => { try { live.col.gpu = JSON.parse(e.data); paintGpuNow(); } catch { /* ignore */ } });
    es.onerror = () => { if (es.readyState === 2) stopStream(); };
  }
  function stopStream() { if (live.col.es) { live.col.es.close(); live.col.es = null; } }

  // ── Normalised views of the data ─────────────────────────────────────────
  function records() {
    let rows;
    if (live.mode === 'collector') rows = live.col.logs.slice();
    else {
      const t0 = Date.now() - win().ms;
      rows = live.probes.filter((r) => Date.parse(r.ts) >= t0 && (!r.base || r.base === live.base));
      const f = live.filters;
      rows = rows.filter((r) => (!f.model || r.model === f.model) && (!f.client || r.client === f.client) && (!f.status || (f.status === 'error' ? r.error || r.status >= 400 : !r.error && r.status < 400)));
    }
    return rows;
  }

  function summaryFromRecords(rows) {
    const ok = rows.filter((r) => !r.error && (r.status || 200) < 400);
    const sum = (k) => rows.reduce((a, r) => a + (Number.isFinite(r[k]) ? r[k] : 0), 0);
    const dec = ok.filter((r) => Number.isFinite(r.decode_tps) && r.decode_tps > 0);
    const tw = dec.reduce((a, r) => a + (r.completion_tokens || 0), 0);
    const pre = ok.map((r) => r.prefill_tps).filter((x) => Number.isFinite(x) && x > 0);
    const ttft = ok.map((r) => r.ttft_ms).filter((x) => Number.isFinite(x));
    return {
      requests: rows.length, errors: rows.length - ok.length,
      prompt_tokens: sum('prompt_tokens'), completion_tokens: sum('completion_tokens'), cached_tokens: sum('cached_tokens'),
      gen_tps: { avg: tw ? dec.reduce((a, r) => a + r.decode_tps * (r.completion_tokens || 0), 0) / tw : null, p50: pctl(dec.map((r) => r.decode_tps), 50), p95: pctl(dec.map((r) => r.decode_tps), 95), peak: dec.length ? Math.max(...dec.map((r) => r.decode_tps)) : null },
      prefill_tps: { avg: pre.length ? pre.reduce((a, b) => a + b, 0) / pre.length : null, peak: pre.length ? Math.max(...pre) : null },
      ttft_ms: { p50: pctl(ttft, 50), p95: pctl(ttft, 95), latest: ttft.length ? ttft[0] : null },
    };
  }

  /** The collector's /api/metrics/summary for the chosen window (flat totals, nested rate stats). */
  function collectorSummary() {
    const s = live.col.summary || {};
    const g = s.gen_tps || {};
    const p = s.prefill_tps || {};
    const tt = s.ttft_ms || {};
    return {
      requests: s.requests, errors: s.errors, prompt_tokens: s.prompt_tokens, completion_tokens: s.completion_tokens, cached_tokens: s.cached_tokens,
      gen_tps: { avg: g.avg ?? s.decode_tps_mean, p50: g.p50, p95: g.p95, peak: g.peak ?? s.decode_tps_peak },
      prefill_tps: { avg: p.avg ?? s.prefill_tps_mean, peak: p.peak },
      ttft_ms: { p50: tt.p50 ?? s.ttft_ms_median, p95: tt.p95 ?? s.ttft_ms_p90, latest: tt.latest ?? s.latest_ttft_ms },
      gpu: s.gpu || null, by_model: s.by_model || {}, by_client: s.by_client || {},
    };
  }

  /** Aligned arrays for the chart stack. */
  function seriesNow() {
    const w = win();
    const now = Date.now();
    if (live.mode === 'collector' && live.col.series && Array.isArray(live.col.series.t)) return live.col.series;
    const t0 = now - w.ms;
    const sm = live.dir.samples.filter((s) => s.t >= t0);
    const out = { t: sm.map((s) => s.t), gen_tps: sm.map((s) => s.gen_tps), concurrency: sm.map((s) => s.concurrency), kv_used: sm.map((s) => s.kv_used), prefill_tps: sm.map(() => null), ttft_ms: sm.map(() => null), completion_tokens: sm.map(() => null) };
    // Probes from this page (in the current filter) are plotted at their own time. Server rows are left
    // undefined there, which line charts step over rather than break on.
    const pts = sm.map((s) => ({ t: s.t, gen_tps: s.gen_tps, concurrency: s.concurrency, kv_used: s.kv_used, prefill_tps: null, ttft_ms: null, completion_tokens: null }));
    records().forEach((r) => {
      const ts = Date.parse(r.ts);
      if (!(ts >= t0)) return;
      pts.push({ t: ts, gen_tps: live.radiance ? r.decode_tps : undefined, concurrency: undefined, kv_used: undefined, prefill_tps: r.prefill_tps ?? null, ttft_ms: r.ttft_ms ?? null, completion_tokens: r.completion_tokens ?? null });
    });
    pts.sort((a, b) => a.t - b.t);
    Object.keys(out).forEach((k) => { out[k] = pts.map((p) => p[k]); });
    return out;
  }

  // ── Chart stack ──────────────────────────────────────────────────────────
  const ROWS = [
    { grp: 'Requests', f: 'gen_tps', label: 'Generation', unit: 'tok/s', kind: () => (live.mode === 'collector' || live.radiance ? 'dot' : 'line'), fmt: fmt1 },
    { grp: 'Requests', f: 'prefill_tps', label: 'Prompt processing', unit: 'tok/s', kind: 'dot', fmt: fmt0 },
    { grp: 'Requests', f: 'ttft_ms', label: 'First token', unit: 'ms', kind: 'dot', fmt: fmt0 },
    { grp: 'Requests', f: 'completion_tokens', label: 'Tokens out', unit: 'per step', kind: 'bar', fmt: fmt0 },
    { grp: 'Load', f: 'concurrency', label: 'In flight', unit: 'requests', kind: 'step', fmt: fmt0, minTop: 1 },
    { grp: 'Load', f: 'kv_used', label: 'KV cache', unit: 'tokens', kind: 'line', fmt: fmtK, minTop: 1 },
    { grp: 'GPU', f: 'vram_used_mib', label: 'VRAM', unit: 'MiB', kind: 'line', fmt: fmt0, gpu: true },
    { grp: 'GPU', f: 'busy_pct', label: 'GPU busy', unit: '%', kind: 'line', fmt: fmt0, gpu: true, max: 100 },
    { grp: 'GPU', f: 'temp_junction_c', label: 'Junction', unit: '°C', kind: 'line', fmt: fmt0, gpu: true },
    { grp: 'GPU', f: 'power_w', label: 'Power', unit: 'W', kind: 'line', fmt: fmt0, gpu: true },
  ];

  function rowSVG(t, v, row, W, t0, t1) {
    const H = 38;
    const vals = v.filter((x) => Number.isFinite(x));
    if (!vals.length) return `<svg class="strip" viewBox="0 0 ${W} ${H}" width="${W}" height="${H}" aria-hidden="true"><line class="strip__base" x1="0" x2="${W}" y1="${H - 0.5}" y2="${H - 0.5}"/></svg>`;
    const kind = typeof row.kind === 'function' ? row.kind() : row.kind;
    const top = row.max || Math.max(row.minTop || 0, niceTicks(Math.max(...vals) || 1, 2).top);
    const x = (ts) => ((ts - t0) / (t1 - t0)) * W;
    const y = (val) => H - 2 - (val / top) * (H - 15);
    let g = '';
    if (kind === 'bar') {
      const bw = Math.max(1.5, (W / Math.max(1, t.length)) * 0.7);
      t.forEach((ts, i) => { if (Number.isFinite(v[i]) && v[i] > 0) g += `<rect x="${(x(ts) - bw / 2).toFixed(1)}" y="${y(v[i]).toFixed(1)}" width="${bw.toFixed(1)}" height="${(H - 2 - y(v[i])).toFixed(1)}"/>`; });
      g = `<g class="strip__bars">${g}</g>`;
    } else if (kind === 'dot') {
      t.forEach((ts, i) => { if (Number.isFinite(v[i])) g += `<circle cx="${x(ts).toFixed(1)}" cy="${y(v[i]).toFixed(1)}" r="2.5"/>`; });
      g = `<g class="strip__dots">${g}</g>`;
    } else {
      let d = '';
      let pen = false;
      t.forEach((ts, i) => {
        if (v[i] === undefined) return;
        if (!Number.isFinite(v[i])) { pen = false; return; }
        const px = x(ts).toFixed(1);
        const py = y(v[i]).toFixed(1);
        if (kind === 'step' && pen) d += `H${px}V${py}`;
        else d += `${pen ? 'L' : 'M'}${px},${py}`;
        pen = true;
      });
      g = `<path class="strip__line" d="${d}"/>`;
    }
    return `<svg class="strip" viewBox="0 0 ${W} ${H}" width="${W}" height="${H}" aria-hidden="true"><line class="strip__base" x1="0" x2="${W}" y1="${H - 0.5}" y2="${H - 0.5}"/>${g}<text class="strip__max" x="2" y="9">${esc(row.fmt(top))}</text></svg>`;
  }

  function lastFinite(a) { for (let i = a.length - 1; i >= 0; i -= 1) if (Number.isFinite(a[i])) return a[i]; return null; }

  function paintCharts() {
    const host = $('#lm-charts');
    if (!host || host.hidden) return;
    const S = seriesNow();
    const w = win();
    const t1 = Date.now();
    const tt = S.t || [];
    const firstIdx = tt.findIndex((_, i) => ROWS.some((r) => Array.isArray(S[r.f]) && Number.isFinite(S[r.f][i]) && S[r.f][i] !== 0));
    const first = firstIdx >= 0 ? tt[firstIdx] : t1;
    const t0 = Math.max(t1 - w.ms, first - Math.max(15e3, (t1 - first) * 0.06));
    const plot = $('#lm-charts .chart-row__plot');
    const W = Math.max(80, Math.floor(plot ? plot.clientWidth - (parseFloat(getComputedStyle(plot).paddingRight) || 0) : host.clientWidth - 200));
    const gpuOk = live.mode === 'collector' && live.col.status && live.col.status.gpu && live.col.status.gpu.available;
    host._series = S;
    host._range = [t0, t1];
    ROWS.forEach((row) => {
      const el = $(`#cr-${row.f}`);
      if (!el) return;
      const v = Array.isArray(S[row.f]) ? S[row.f] : [];
      const avail = row.gpu ? gpuOk : true;
      el.hidden = !avail;
      if (!avail) return;
      $('.chart-row__plot', el).innerHTML = rowSVG(S.t || [], v, row, W, t0, t1);
      let lv = lastFinite(v);
      if (row.f === 'completion_tokens') {
        const exact = live.mode === 'collector' && live.col.summary ? Number(live.col.summary.completion_tokens) : NaN;
        lv = Number.isFinite(exact) ? exact : v.reduce((a, x) => a + (Number.isFinite(x) ? x : 0), 0);
      }
      const g = live.col.gpu && live.col.gpu.sample ? live.col.gpu.sample : live.col.gpu;
      if (row.gpu && g && Number.isFinite(g[row.f])) lv = g[row.f];
      if (row.f === 'gen_tps') $('.chart-row__k span', el).textContent = live.mode === 'direct' && !live.radiance ? 'Server throughput, 2 s' : 'Generation';
      if (row.f === 'completion_tokens') { const u = $('.chart-row__k small', el); u._u = null; u.textContent = live.mode === 'direct' ? `this page, ${w.label}` : `in ${w.label}`; }
      $('.chart-row__v', el).textContent = row.fmt(lv);
      el._v = null;
      el.setAttribute('aria-label', `${row.label}: latest ${row.fmt(lv)} ${row.unit}, peak ${row.fmt(v.filter(Number.isFinite).length ? Math.max(...v.filter(Number.isFinite)) : null)} over ${w.label}`);
    });
    const gpuNote = $('#lm-gpu-note');
    if (gpuNote) gpuNote.hidden = gpuOk;
    const cg = $('#cg-gpu');
    if (cg) cg.hidden = !gpuOk;
    const ax = $('#lm-axis');
    if (ax) ax.innerHTML = `<span>${esc(fmtAxis(t0, t1 - t0))}</span><span>${esc(fmtAxis(t1, t1 - t0))}</span>`;
    if (host._hoverTs != null && crossAt) crossAt(host._hoverTs);
  }

  let crossAt = null;
  const durMs = (s) => { const m = String(s).match(/^(\d+)([smh])$/); return m ? Number(m[1]) * { s: 1e3, m: 60e3, h: 3600e3 }[m[2]] : 10e3; };
  function wireCrosshair() {
    const host = $('#lm-charts');
    const line = $('#lm-cross');
    const tip = $('#lm-cross-t');
    const reset = () => {
      line.hidden = true; tip.hidden = true;
      ROWS.forEach((row) => { const el = $(`#cr-${row.f}`); if (el && el._v) $('.chart-row__v', el).textContent = el._v; });
      const tok = $('#cr-completion_tokens .chart-row__k small');
      if (tok && tok._u != null) { tok.textContent = tok._u; tok._u = null; }
      const hint = $('.chart-group small', host);
      if (hint && hint._u != null) { hint.textContent = hint._u; hint._u = null; }
    };
    const box = () => $('.chart-row:not([hidden]) .chart-row__plot svg', host) || $('.chart-row__plot', host);
    host.addEventListener('pointermove', (e) => {
      const plot = box();
      if (!plot || !host._series) return;
      const r = plot.getBoundingClientRect();
      const fx = (e.clientX - r.left) / r.width;
      if (fx < 0 || fx > 1) { host._hoverTs = null; reset(); return; }
      const [t0, t1] = host._range;
      host._hoverTs = t0 + fx * (t1 - t0);
      crossAt(host._hoverTs);
    });
    crossAt = (ts) => {
      const plot = box();
      if (!plot || !host._series) return;
      const [t0, t1] = host._range;
      if (ts < t0 || ts > t1) { host._hoverTs = null; reset(); return; }
      const r = plot.getBoundingClientRect();
      const fx = (ts - t0) / (t1 - t0);
      const S = host._series;
      const stepMs = live.mode === 'collector' ? durMs(win().step) : 2000;
      const tol = Math.max(stepMs * 0.75, (t1 - t0) * 0.012);
      let best = -1;
      let bd = Infinity;
      (S.t || []).forEach((x, i) => { const dd = Math.abs(x - ts); if (dd < bd) { bd = dd; best = i; } });
      if (bd > tol) best = -1;
      const near = (arr) => {
        let k = -1;
        let kd = tol;
        (S.t || []).forEach((x, i) => { const dd = Math.abs(x - ts); if (dd <= kd && Number.isFinite(arr[i])) { kd = dd; k = i; } });
        return k;
      };
      const hr = host.getBoundingClientRect();
      const lx = r.left - hr.left + fx * r.width;
      const first = $('.chart-row:not([hidden])', host);
      line.hidden = false;
      line.style.left = `${lx}px`;
      if (first) line.style.top = `${first.getBoundingClientRect().top - hr.top}px`;
      tip.hidden = false;
      tip.textContent = fmtTime(best >= 0 ? S.t[best] : ts);
      const hint = $('.chart-group small', host);
      if (hint) { if (hint._u == null) hint._u = hint.textContent; hint.textContent = `Showing ${fmtTime(best >= 0 ? S.t[best] : ts)}; move off the graphs for the latest reading`; }
      const half = tip.offsetWidth / 2 + 2;
      tip.style.left = `${Math.min(hr.width - half, Math.max(half, lx))}px`;
      const tok = $('#cr-completion_tokens .chart-row__k small');
      if (tok) { if (tok._u == null) tok._u = tok.textContent; tok.textContent = `per ${live.mode === 'collector' ? win().step.replace(/(\d+)([smh])$/, '$1 $2') : 'sample'}`; }
      ROWS.forEach((row) => {
        const el = $(`#cr-${row.f}`);
        if (!el || el.hidden) return;
        const vEl = $('.chart-row__v', el);
        if (el._v == null) el._v = vEl.textContent;
        const arr = S[row.f] || [];
        const k = near(arr);
        vEl.textContent = k >= 0 ? row.fmt(arr[k]) : '—';
      });
    };
    host.addEventListener('pointerleave', () => { host._hoverTs = null; reset(); ROWS.forEach((row) => { const el = $(`#cr-${row.f}`); if (el) el._v = null; }); });
  }

  // ── Rendering ────────────────────────────────────────────────────────────
  function renderLiveFrame() {
    const view = $('#view-live');
    if (!view || !$('#lm-root')) return;
    const online = live.status === 'online';
    $('#lm-connect').hidden = online && !live.editing;
    $('#lm-console').hidden = !online;
    $('#conn-off').hidden = managed || !(online || live.status === 'auth');
    const st = $('#conn-status');
    const lead = { idle: '', checking: 'Connecting…', online: '', auth: 'Key needed.', offline: 'Offline.' }[live.status];
    const html = lead || live.detail ? `${connDot(live.status)}<b>${esc(lead)}</b> ${esc(live.detail)}` : '';
    if (st.innerHTML !== html) st.innerHTML = html;
    renderHelp();
    if (!online) return;
    $('#lm-model-btn').hidden = managed || live.radiance;
    const c = live.card;
    const p = c && c.parameters ? c.parameters : {};
    const prof = profileForCard(c);
    const bits = [
      ['Model', c ? c.id : 'none loaded'],
      ['Profile', prof.length ? prof.map((x) => splitName(x.name)[1]).join(' or ') : c ? 'not a recipe profile' : '—'],
      ['Context', p.max_seq_len != null ? `${fmt(p.max_seq_len)}` : '—'],
      ['Cache', p.cache_mode || '—'],
      ['Batch', p.max_batch_size != null ? `${p.max_batch_size}×` : '—'],
      ['Draft', (p.draft && p.draft.id) || live.draftId || (live.radiance ? '—' : 'none')],
      ['Latency', live.latencyMs != null ? `${Math.round(live.latencyMs)} ms` : '—'],
    ];
    $('#lm-srv').innerHTML = `<p class="srvbar__where">${connDot('online')}<code>${esc(live.base)}</code> <span class="tag">${live.radiance ? 'Radiance' : 'TabbyAPI'} ${live.mode === 'collector' ? 'via collector' : 'direct'}</span></p>
      <dl class="srvbar__facts">${bits.map(([k, v]) => `<div><dt>${esc(k)}</dt><dd>${esc(v)}</dd></div>`).join('')}</dl>`;
    $('#lm-window').hidden = false;
    $$('[data-win]').forEach((b) => b.setAttribute('aria-pressed', String(b.dataset.win === live.window)));
    $('#lm-export-csv').hidden = demo || live.mode !== 'collector';
    $('#lm-export-jsonl').hidden = demo || live.mode !== 'collector';
    $('#lf-run').hidden = live.mode !== 'collector';
    $('#lm-export-json').hidden = !demo && live.mode === 'collector';
    $('#lm-clear').hidden = live.mode === 'collector';
    if (live.mode === 'collector') {
      $('#lm-export-csv').href = `${live.base}/api/export.csv`;
    }
    renderScope();
    renderLiveData();
  }

  function paintGpuNow() {
    const el = $('#lm-gpu-now');
    if (!el) return;
    const g = live.col.gpu || (live.col.health && live.col.health.gpu) || null;
    if (live.mode !== 'collector' || !g || g.available === false) { el.hidden = true; return; }
    el.hidden = false;
    const s = g.sample || g;
    const vram = Number.isFinite(s.vram_used_mib) ? `${fmt1(s.vram_used_mib / 1024)} / ${fmt1((s.vram_total_mib || 0) / 1024)} GiB` : '—';
    el.innerHTML = [['VRAM', vram], ['Busy', Number.isFinite(s.busy_pct) ? `${fmt0(s.busy_pct)}%` : '—'], ['Junction', Number.isFinite(s.temp_junction_c) ? `${fmt0(s.temp_junction_c)} °C` : '—'], ['Power', Number.isFinite(s.power_w) ? `${fmt0(s.power_w)} W` : '—']]
      .map(([k, v]) => `<div><dt>${k}</dt><dd>${esc(v)}</dd></div>`).join('');
  }

  function renderLiveData() {
    if (!$('#lm-console') || $('#lm-console').hidden) return;
    const rows = records();
    const S = live.mode === 'collector' ? collectorSummary() : summaryFromRecords(rows);
    const warn = live.mode === 'collector' && live.col.health && Array.isArray(live.col.health.warnings) ? live.col.health.warnings : [];
    const wEl = $('#lm-warn');
    const wHtml = warn.length ? warn.map((x) => `<li>${esc(x)}</li>`).join('') : '';
    if (wEl.innerHTML !== wHtml) wEl.innerHTML = wHtml;
    wEl.hidden = !warn.length;
    paintGpuNow();

    // Window summary: one line of figures, each with its scope.
    const srv = live.mode === 'direct' && live.dir.srv && !live.dir.srv.missing ? live.dir.srv : null;
    const figs = [
      ['Requests', `${fmt0(S.requests)}${S.errors ? ` <small class="is-bad">${fmt0(S.errors)} failed</small>` : ''}`],
      ['Tokens', `${fmtK((S.prompt_tokens || 0) + (S.completion_tokens || 0))} <small>${fmtK(S.prompt_tokens)} in, ${fmtK(S.completion_tokens)} out${S.cached_tokens ? `, ${fmtK(S.cached_tokens)} cached` : ''}</small>`],
      ['Generation', `${fmt1(S.gen_tps.avg)} <small>tok/s avg, p95 ${fmt1(S.gen_tps.p95)}, peak ${fmt1(S.gen_tps.peak)}</small>`],
      ['Prompt processing', `${fmt0(S.prefill_tps.avg)} <small>tok/s avg, peak ${fmt0(S.prefill_tps.peak)}</small>`],
      ['First token', `${fmtMs(S.ttft_ms.p50)} <small>p50, p95 ${fmtMs(S.ttft_ms.p95)}</small>`],
    ];
    const G = S.gpu;
    if (G && G.vram_used_mib) {
      const pk = (o, f) => (o && Number.isFinite(o.peak) ? f(o.peak) : '—');
      figs.push(['GPU in this window', `${pk(G.vram_used_mib, (v) => fmt1(v / 1024))} <small>GiB VRAM peak, ${pk(G.temp_junction_c, fmt0)} °C junction peak, ${pk(G.power_w, fmt0)} W peak</small>`]);
    }
    if (srv) figs.push(['Server since start', `${fmtK(srv.generated_tokens)} <small>tokens out, ${fmtK(srv.prefilled_tokens)} prompt, ${fmt0(srv.completed)} requests, all clients</small>`]);
    const sumHtml = figs.map(([k, v]) => `<div><dt>${esc(k)}</dt><dd>${v}</dd></div>`).join('');
    const sEl = $('#lm-summary');
    if (sEl.innerHTML !== sumHtml) sEl.innerHTML = sumHtml;

    paintCharts();

    // Breakdowns
    const bm = live.mode === 'collector' ? S.by_model : groupBy(rows, 'model');
    const bc = live.mode === 'collector' ? S.by_client : groupBy(rows, 'client');
    const btab = (title, obj, key) => {
      const ent = Object.entries(obj || {}).sort((a, b) => (b[1].requests || 0) - (a[1].requests || 0));
      return `<table class="tbl tbl--mini"><caption>${esc(title)}</caption><thead><tr><th scope="col">${esc(key)}</th><th scope="col" class="num">Requests</th><th scope="col" class="num">Tokens</th><th scope="col" class="num">Gen <span class="hide-sm">tok/s</span></th></tr></thead><tbody>${ent.length ? ent.map(([k, v]) => `<tr><th scope="row">${esc(k && k !== 'unknown' ? k.replace(/-EXL3.*$/i, '') : 'no model')}</th><td class="num">${fmt0(v.requests)}</td><td class="num">${fmtK(v.total_tokens ?? ((v.prompt_tokens || 0) + (v.completion_tokens || 0)))}</td><td class="num">${fmt1(v.decode_tps_mean ?? v.gen_tps_avg ?? null)}</td></tr>`).join('') : `<tr><td colspan="4" class="tbl__empty">${filtered() ? 'No matching requests' : 'No requests yet'}</td></tr>`}</tbody></table>`;
    };
    const ctab = (obj) => {
      const ent = Object.entries(obj || {}).sort((a, b) => (b[1].requests || 0) - (a[1].requests || 0));
      return `<table class="tbl tbl--mini"><caption>By client</caption><thead><tr><th scope="col">Client</th><th scope="col" class="num">Requests</th><th scope="col" class="num">Failed</th><th scope="col" class="num">Tokens</th></tr></thead><tbody>${ent.length ? ent.map(([k, v]) => `<tr><th scope="row">${esc(k || '—')}</th><td class="num">${fmt0(v.requests)}</td><td class="num">${v.errors ? `<span class="is-bad">${fmt0(v.errors)}</span>` : '0'}</td><td class="num">${fmtK(v.total_tokens ?? ((v.prompt_tokens || 0) + (v.completion_tokens || 0)))}</td></tr>`).join('') : `<tr><td colspan="4" class="tbl__empty">${filtered() ? 'No matching requests' : 'No requests yet'}</td></tr>`}</tbody></table>`;
    };
    const bHtml = btab('By model', bm, 'Model') + ctab(bc);
    const bEl = $('#lm-breakdown');
    if (bEl.innerHTML !== bHtml) bEl.innerHTML = bHtml;

    // Filters keep their choices; options come from what has been seen.
    const all = live.mode === 'collector' ? live.col.logs : [...live.probes];
    const seen = live.seen || (live.seen = { model: new Set(), client: new Set(), run_id: new Set() });
    all.forEach((r) => ['model', 'client', 'run_id'].forEach((k) => { if (r[k]) seen[k].add(r[k]); }));
    if (live.mode === 'collector' && !filtered()) {
      Object.keys(S.by_model || {}).forEach((k) => { if (k && k !== 'unknown') seen.model.add(k); });
      Object.keys(S.by_client || {}).forEach((k) => { if (k) seen.client.add(k); });
    }
    ['model', 'client', 'run_id'].forEach((k) => { if (live.filters[k]) seen[k].add(live.filters[k]); });
    const opts = (k) => Array.from(seen[k]).sort();
    fillSelect('#lf-model', opts('model'), live.filters.model, 'All models');
    fillSelect('#lf-client', opts('client'), live.filters.client, 'All clients');
    fillSelect('#lf-run', opts('run_id'), live.filters.run_id, 'All runs');
    if (live.mode === 'collector') {
      const w = win();
      $('#lm-export-jsonl').href = `${live.base}/api/logs?${new URLSearchParams({ format: 'jsonl', limit: '10000', since: new Date(Date.now() - w.ms).toISOString(), ...scopeParams(), ...(live.filters.status ? { status: live.filters.status } : {}) })}`;
    }
    renderServerRecent();

    renderLog(rows);
  }

  function groupBy(rows, key) {
    const o = Object.create(null);
    rows.forEach((r) => {
      const k = r[key] || '';
      const g = o[k] || (o[k] = { requests: 0, prompt_tokens: 0, completion_tokens: 0, _w: 0, _s: 0 });
      g.requests += 1;
      g.prompt_tokens += r.prompt_tokens || 0;
      g.completion_tokens += r.completion_tokens || 0;
      if (Number.isFinite(r.decode_tps) && r.completion_tokens) { g._w += r.completion_tokens; g._s += r.decode_tps * r.completion_tokens; }
    });
    Object.values(o).forEach((g) => { g.decode_tps_mean = g._w ? g._s / g._w : null; });
    return o;
  }

  function fillSelect(sel, values, cur, allLabel) {
    const el = $(sel);
    if (!el) return;
    const sig = values.join('|');
    if (el.dataset.sig === sig) return;
    el.dataset.sig = sig;
    el.innerHTML = `<option value="">${esc(allLabel)}</option>${values.map((v) => `<option value="${esc(v)}">${esc(v)}</option>`).join('')}`;
    el.value = cur || '';
  }

  function renderLog(rows) {
    const tb = $('#lm-log');
    const shown = rows.slice(0, 200);
    const sig = JSON.stringify([live.window, live.mode, filtered(), rows.length, shown.map((r) => [r.id, r.status, r.completion_tokens, r.error, live.openRows.has(r.id)])]);
    if (tb.dataset.sig === sig) return;
    tb.dataset.sig = sig;
    const focusedId = root.activeElement && root.activeElement.dataset ? root.activeElement.dataset.row : null;
    $('#lm-log-count').textContent = live.mode === 'direct'
      ? `${fmt0(rows.length)} from this page${filtered() ? ', filtered' : ''}`
      : `${fmt0(rows.length)} request${rows.length === 1 ? '' : 's'} in the last ${win().label}${filtered() ? ', filtered' : ''}${rows.length > 200 ? ', newest 200 shown' : ''}`;
    if (!rows.length) {
      tb.innerHTML = `<tr><td colspan="9" class="tbl__empty">${filtered() ? 'No matching requests. <button type="button" class="link-btn" data-clear-filters>Clear filters</button>' : demo ? 'Start a model in Models to see simulated requests.' : live.mode === 'collector' ? 'No requests in this window. Connect a client or run a probe.' : 'No requests yet. Run a probe, or start the collector to log every harness.'}</td></tr>`;
      return;
    }
    tb.innerHTML = shown.map((r) => {
      const bad = r.error || (r.status && r.status >= 400);
      const open = live.openRows.has(r.id);
      const model = r.model ? r.model.replace(/-EXL3.*$/i, '') : '—';
      const detail = open ? `<tr class="log__detail"><td colspan="9"><dl class="log__dl">${[
        ['Input tokens', fmt0(r.prompt_tokens)], ['Cached tokens', fmt0(r.cached_tokens)], ['Output tokens', fmt0(r.completion_tokens)],
        ['Prefill', r.prefill_tps == null ? '—' : fmt0(r.prefill_tps) + ' tok/s'], ['Decode', r.decode_tps == null ? '—' : fmt1(r.decode_tps) + ' tok/s'], ['First token', fmtMs(r.ttft_ms)],
        ['Request', r.id], ['Started', new Date(r.ts).toLocaleString()], ['Client', `${r.client || '—'}${r.ua ? ` (${r.ua})` : ''}`], ['Model', r.model || '—'],
        ['Run', r.run_id || '—'], ['Tag', r.tag || '—'], ['Finish', r.finish_reason || '—'], ['Effort', r.reasoning_effort || '—'],
        ['Drafts accepted', Number.isFinite(r.draft_total) && r.draft_total ? `${fmt0(r.draft_accepted)} of ${fmt0(r.draft_total)} (${fmt1(100*r.draft_accepted/r.draft_total)}%)` : '—'],
        ['Tool calls', r.tools ? fmt0(r.tool_calls || 0) : '—'], ['Duration', fmtMs(r.duration_ms)], ['Error', r.error || '—'],
      ].map(([k, v]) => `<div><dt>${esc(k)}</dt><dd>${esc(v)}</dd></div>`).join('')}</dl>${r.text ? `<pre class="log__text">${esc(r.text)}</pre>` : ''}</td></tr>` : '';
      return `<tr class="log__row${bad ? ' is-bad' : ''}${open ? ' is-open' : ''}">
        <td><button type="button" class="log__open" data-row="${esc(r.id)}" aria-expanded="${open}" aria-label="Details for request at ${esc(fmtTime(r.ts))}">${esc(fmtTime(r.ts))}</button></td>
        <td>${esc(r.client || '—')}</td>
        <td class="hide-sm" title="${esc(r.model || '')}">${esc(model)}</td>
        <td>${bad ? `<span class="is-bad">${esc(r.error ? 'error' : r.status)}</span>` : esc(r.finish_reason || 'ok')}</td>
        <td class="num hide-sm">${fmtK(r.prompt_tokens)}${r.cached_tokens ? ` <small title="${fmt0(r.cached_tokens)} of these prompt tokens came from the cache">${fmtK(r.cached_tokens)} cached</small>` : ''}</td>
        <td class="num">${fmtK(r.completion_tokens)}</td>
        <td class="num hide-sm">${fmtMs(r.ttft_ms)}</td>
        <td class="num">${fmt1(r.decode_tps)}</td>
        <td class="num hide-md">${fmt0(r.prefill_tps)}</td>
      </tr>${detail}`;
    }).join('');
    if (focusedId) { const again = $(`[data-row="${CSS.escape(focusedId)}"]`); if (again) again.focus({ preventScroll: true }); }
  }

  /** Direct mode only: the server's own recent jobs (any client). /v1/status gives no start time or model per job. */
  function renderServerRecent() {
    const el = $('#lm-srvrecent');
    if (!el) return;
    const srv = live.mode === 'direct' && live.dir.srv && !live.dir.srv.missing ? live.dir.srv : null;
    el.hidden = !srv || $('#lm-requests').hidden;
    if (!srv) return;
    const rows = [...srv.jobs, ...srv.recent].slice(0, 12);
    const html = `<h2 class="h2">Recent server jobs <span class="log__count">${fmt0(srv.jobs.length)} in flight; any client, from /v1/status, without start times</span></h2>
      <div class="tbl-wrap"><table class="tbl"><thead><tr><th scope="col">Job</th><th scope="col">State</th><th scope="col" class="num">Prompt</th><th scope="col" class="num hide-sm">Cached</th><th scope="col" class="num">Output</th><th scope="col" class="num hide-sm">Duration</th></tr></thead>
      <tbody>${rows.length ? rows.map((j) => `<tr><th scope="row" class="mono">${esc(j.label || j.request_id)}</th><td>${esc(j.stage === 'finished' ? (j.finish_reason || 'finished') : j.stage)}</td><td class="num">${fmtK(j.prompt_tokens)}</td><td class="num hide-sm">${fmtK(j.cached_tokens)}</td><td class="num">${fmtK(j.gen_tokens)}</td><td class="num hide-sm">${Number.isFinite(j.duration) ? `${fmt1(j.duration)} s` : '—'}</td></tr>`).join('') : '<tr><td colspan="6" class="tbl__empty">Nothing yet since the server started.</td></tr>'}</tbody></table></div>`;
    if (el.innerHTML !== html) el.innerHTML = html;
  }

  const FILTER_NAMES = { model: 'Model', client: 'Client', status: 'Result', run_id: 'Run' };
  function renderScope() {
    const f = live.filters;
    const on = Object.entries(f).filter(([, v]) => v);
    const who = f.client ? `from ${f.client}` : 'from every client';
    $('#lm-scope').textContent = live.mode === 'collector'
      ? `${demo ? 'Simulated requests' : 'Requests'} ${who}`
      : `Probes from this page to this server, last ${win().label}. Use the collector to log requests from every harness.`;
    const chips = $('#lm-active');
    const html = on.length ? `${on.map(([k, v]) => `<span class="fchip">${esc(FILTER_NAMES[k])}: <b>${esc(k === 'status' ? (v === 'error' ? 'failed' : 'succeeded') : v.replace(/-EXL3.*$/i, ''))}</b></span>`).join('')}<button type="button" class="link-btn" data-clear-filters>Clear filters</button>` : '';
    if (chips.innerHTML !== html) chips.innerHTML = html;
    chips.hidden = !on.length;
  }

  function resetSessionUi() {
    modelOp.busy = false;
    const a = $('#lm-admin'); if (a) a.value = '';
    const s = $('#lm-load-status'); if (s) s.textContent = '';
    const po = $('#lm-probe-out'); if (po) { po.hidden = true; po.textContent = ''; }
    const mp = $('#lm-model'); if (mp) mp.hidden = true;
    const mb = $('#lm-model-btn'); if (mb) mb.setAttribute('aria-expanded', 'false');
    live.openRows.clear();
    live.seen = null;
    live.filters = { model: '', client: '', status: '', run_id: '' };
    ['model', 'client', 'status', 'run'].forEach((k) => { const el = $(`#lf-${k}`); if (el) el.value = ''; });
  }

  function renderHelp() {
    const el = $('#lm-help-body');
    if (!el) return;
    const d = state.data;
    const prof = d.profiles.find((x) => x.id === state.heroId) || d.profiles[0];
    const lead = live.status === 'auth' ? 'The server wants an API key.'
      : live.status === 'offline' ? `Nothing answered at ${live.base}. Check the model server. If the container blocks browser requests, connect through the collector.` : '';
    el.innerHTML = `${lead ? `<p class="help__lead">${esc(lead)}</p>` : ''}
      <ol class="help__steps">
        <li><span>Start the model.</span>${cmdInline(prof.commands.host || prof.commands.container)}</li>
        ${prof.commands.host ? `<li><span>Host installs: copy the API key.</span>${cmdInline(d.serving.auth.key_cmd)}</li>` : ''}
        <li><span>Optional: start the collector, then connect to <code>http://127.0.0.1:8097</code> for GPU graphs and a log of every harness.</span>${cmdInline('python3 serve/tabby_telemetry.py')}</li>
      </ol>`;
    if ((live.status === 'offline' || live.status === 'auth') && !el.dataset.opened) { $('#lm-help').open = true; el.dataset.opened = '1'; }
  }

  // ── Probes ───────────────────────────────────────────────────────────────
  async function runProbe(kind) {
    if (demo || live.run || live.status !== 'online' || (managed && (!session.writable || session.offline || session.active?.state !== 'ready'))) return;
    const btns = $$('[data-probe]');
    const ctrl = new AbortController();
    live.run = { ctrl, kind };
    btns.forEach((b) => { b.disabled = b.dataset.probe !== kind; b.textContent = b.dataset.probe === kind ? 'Stop' : b.dataset.label; });
    const out = $('#lm-probe-out');
    out.hidden = false;
    out.textContent = `${PROBES[kind].label} probe running…`;
    let rec;
    if (live.mode === 'collector') {
      const r = await apiFetch('/api/probe', { method: 'POST', body: { kind, max_tokens: PROBES[kind].max }, timeout: 120000, signal: ctrl.signal });
      const j = r.json || {};
      rec = { ok: r.ok && j.ok !== false, error: r.ok ? j.error : errText(r), gen: j.gen_tps, ttft: j.ttft_ms, pre: j.prompt_tps, tokens: j.completion_tokens, tool: j.tool_call_ok };
      clearTimeout(live.loopT);
      collectorTick();
    } else {
      const body = JSON.parse(JSON.stringify(PROBES[kind].body));
      body.max_tokens = PROBES[kind].max;
      if (live.card && live.card.id) body.model = live.card.id;
      const fam = live.card ? familyOfModel(live.card.id) : null;
      if (fam && servingFamilies()[fam].reasoning_efforts.includes('off')) body.reasoning_effort = 'off';
      const r = await streamChat(body, ctrl.signal, (x) => { out.textContent = `${PROBES[kind].label} probe: ${fmt0(x.chunks)} chunks…`; });
      const m = runMetrics(r);
      const tool = kind === 'tool' && !r.error ? checkToolCall(r) : null;
      const record = {
        id: `probe-${Date.now().toString(36)}`, ts: new Date(Date.now() - (performance.now() - r.t0)).toISOString(), client: 'this page', base: live.base, model: body.model || '',
        status: r.error ? 0 : 200, error: r.error || (tool && !tool.ok ? tool.why : null), finish_reason: r.finish, prompt_tokens: m.promptTokens, cached_tokens: m.cached,
        completion_tokens: m.est ? null : m.tokens, ttft_ms: m.ttft, duration_ms: r.tLast != null ? r.tLast - r.t0 : null, decode_tps: m.decode, prefill_tps: m.prefill,
        draft_accepted: m.accepted, draft_total: m.drafted, tools: kind === 'tool', tool_calls: r.toolCalls.length, reasoning_effort: body.reasoning_effort || null,
        text: (r.text || r.toolCalls.map((c) => `${c.name}(${c.arguments})`).join('\n')).slice(0, 2000),
      };
      if (r.error !== 'stopped') { live.probes.unshift(record); live.probes = live.probes.slice(0, 500); storageSet(LS_PROBES, live.probes); }
      rec = { ok: !record.error, error: record.error, gen: m.decode, ttft: m.ttft, pre: m.prefill, tokens: m.tokens, tool: tool ? tool.ok : null };
    }
    live.run = null;
    btns.forEach((b) => { b.disabled = false; b.textContent = b.dataset.label; });
    out.textContent = rec.ok
      ? `${PROBES[kind].label}: ${fmt1(rec.gen)} tok/s, first token ${fmtMs(rec.ttft)}, prompt ${fmt0(rec.pre)} tok/s${rec.tool != null ? `, tool call ${rec.tool ? 'valid' : 'invalid'}` : ''}.`
      : `${PROBES[kind].label} failed: ${rec.error || 'no response'}.`;
    renderLiveData();
  }

  // ── Load / unload ────────────────────────────────────────────────────────
  /**
   * POST /v1/model/load body for a recipe profile. TabbyAPI e0a192d8 takes every recipe setting per request; only
   * model_dir, draft_model_dir, memory.* (e.g. sysmem_recurrent_cache) and the EXL3_* environment stay as started.
   */
  function loadBody(p) {
    const fam = servingFamilies()[p.family] || {};
    const split = (String(p.cpu_split).match(/SPLIT=(\d+)/) || [])[1];
    const toks = (String(p.drafter).match(/(\d+)\s*tokens/) || [])[1];
    const rows = (String(p.drafter).match(/(\d+)\s*rows/) || [])[1];
    const body = {
      model_name: fam.served_model,
      max_seq_len: p.max_seq_len,
      cache_size: p.max_seq_len + 256,
      cache_mode: (String(p.kv_cache).match(/\b(Q[2-8]|FP16)\b/i) || ['Q4'])[0].toUpperCase(),
      chunk_size: p.chunk_size,
      max_batch_size: p.max_batch_size,
      vision: !!p.vision,
      ...(p.vision ? { vision_offload: true } : {}),
      reasoning: !!fam.reasoning,
      tool_format: fam.tool_format,
      ...(fam.prompt_template ? { prompt_template: fam.prompt_template } : {}),
      ...(split ? { cpu_moe_split_experts: Number(split) } : {}),
    };
    if (fam.draft_model) {
      body.draft_model = { ...(fam.draft_mode === 'mtp' ? {} : { draft_model_name: fam.draft_model }), draft_mode: fam.draft_mode || 'model', draft_cache_mode: 'Q4', ...(fam.draft_options || {}), ...(toks ? { draft_num_tokens: Number(toks) } : {}), ...(rows ? { draft_max_rows: Number(rows) } : {}) };
    }
    return body;
  }

  const modelOp = { busy: false };
  function renderModelPanel() {
    const sel = $('#lm-load-profile');
    if (!sel) return;
    const p = state.data.profiles.find((x) => x.id === sel.value) || state.data.profiles[0];
    const loadedIds = new Set(profileForCard(live.card).map((x) => x.id));
    $$('option', sel).forEach((o) => { const pr = state.data.profiles.find((x) => x.id === o.value); o.textContent = `${splitName(pr.name).join(', ')}${loadedIds.has(o.value) ? (loadedIds.size === 1 ? ' (loaded)' : ' (matches the loaded model)') : ''}`; });
    $('#lm-load-body').textContent = JSON.stringify(loadBody(p), null, 2);
    const loaded = live.card ? live.card.id : null;
    $('#lm-unload').disabled = modelOp.busy || !loaded;
    $('#lm-load').disabled = modelOp.busy;
    const same = loadedIds.size === 1 && loadedIds.has(p.id);
    $('#lm-load').textContent = modelOp.busy ? 'Loading…' : same ? 'Reload this profile' : loaded ? 'Switch to this profile' : 'Load this profile';
    $('#lm-load').classList.toggle('btn--primary', !same);
  }

  async function modelLoad() {
    const p = state.data.profiles.find((x) => x.id === $('#lm-load-profile').value);
    const admin = $('#lm-admin').value.trim();
    const st = $('#lm-load-status');
    if (!admin) { st.textContent = 'Loading needs the admin key (admin_key in tabbyAPI/api_tokens.yml).'; $('#lm-admin').focus(); return; }
    modelOp.busy = true;
    renderModelPanel();
    st.textContent = `Loading ${splitName(p.name).join(', ')}…`;
    const gen = live.gen;
    let ok = false;
    let msg = '';
    try {
      const res = await fetch(`${live.base}/v1/model/load`, { method: 'POST', headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${admin}` }, body: JSON.stringify(loadBody(p)) });
      if (!res.ok || !res.body) {
        let j = null;
        try { j = await res.json(); } catch { j = null; }
        msg = errText({ status: res.status, json: j });
      } else {
        await readSse(res.body, (data) => {
          try {
            const j = JSON.parse(data.trim());
            if (j.error) { msg = j.error.message || String(j.error); return false; }
            st.textContent = `Loading ${j.model_type || 'model'}: ${fmt0(j.module)} of ${fmt0(j.modules)} modules${j.status === 'finished' ? ', done' : ''}`;
            if (j.model_type === 'model' && j.status === 'finished') ok = true;
          } catch { /* keep reading */ }
          return false;
        });
        if (!ok && !msg) ok = true; // a stream that ends cleanly without an error frame finished loading
      }
    } catch (err) {
      msg = err && err.message ? err.message : 'no response';
    }
    modelOp.busy = false;
    st.textContent = ok ? `Loaded ${splitName(p.name).join(', ')}.` : `Load failed: ${msg}`;
    if (gen === live.gen) probeServer({ quiet: true });
    renderModelPanel();
  }

  async function modelUnload() {
    const admin = $('#lm-admin').value.trim();
    const st = $('#lm-load-status');
    if (!admin) { st.textContent = 'Unloading needs the admin key.'; $('#lm-admin').focus(); return; }
    modelOp.busy = true;
    renderModelPanel();
    const r = await apiFetch('/v1/model/unload', { method: 'POST', key: admin, timeout: 60000 });
    modelOp.busy = false;
    st.textContent = r.ok ? 'Model unloaded.' : `Unload failed: ${errText(r)}`;
    probeServer({ quiet: true });
    renderModelPanel();
  }

  function initLive() {
    loadConn();
    $('#view-live').innerHTML = `
      <div id="lm-root">
        <p id="metrics-error" role="status" hidden>Some activity data is unavailable. Retrying…</p>
        <h1 class="sr-only">Live monitor</h1>
        <section class="connect" id="lm-connect" aria-label="Connection">
          <form class="conn" id="conn-form" novalidate>
            <div class="field field--grow"><label class="label" for="conn-url">Server</label>
              <input class="input" id="conn-url" type="url" inputmode="url" autocomplete="off" spellcheck="false" value="${esc(live.base)}" aria-describedby="conn-url-hint">
              <span class="field__hint" id="conn-url-hint">Model server on :8096, or the collector on :8097 for GPU graphs and every harness.</span></div>
            <div class="field"><label class="label" for="conn-key">API key</label>
              <input class="input" id="conn-key" type="password" autocomplete="off" spellcheck="false" placeholder="Blank if auth is off" value="${esc(live.key)}">
              <label class="check"><input type="checkbox" id="conn-remember"${live.remember ? ' checked' : ''}><span>Remember on this device</span></label></div>
            <div class="conn__go"><button class="btn btn--primary" type="submit" id="conn-go">Connect</button></div>
          </form>
          <p class="conn__status" id="conn-status" role="status" aria-live="polite"></p>
          <details class="disc" id="lm-help"><summary>How to connect</summary><div id="lm-help-body"></div></details>
        </section>

        <div id="lm-console" hidden>
          <section class="srvbar" aria-label="Server">
            <div id="lm-srv" class="srvbar__main"></div>
            <dl class="srvbar__gpu" id="lm-gpu-now" hidden></dl>
            <div class="srvbar__acts">
              <span class="srvbar__lbl">Probe</span>
              ${Object.entries(PROBES).map(([k, v]) => `<button type="button" class="btn btn--sm" data-probe="${k}" data-label="${esc(v.label)}">${esc(v.label)}</button>`).join('')}
              <button type="button" class="btn btn--sm btn--quiet" id="lm-model-btn" aria-expanded="false" aria-controls="lm-model">Model</button>
              <button type="button" class="btn btn--sm btn--quiet" id="conn-edit">Connection</button>
              <button type="button" class="btn btn--sm btn--quiet" id="conn-off">Disconnect</button>
            </div>
          </section>
          <section class="modelpanel" id="lm-model" aria-label="Load or unload a model" hidden>
            <div class="modelpanel__row">
              <div class="field"><label class="label" for="lm-load-profile">Profile to load</label>
                <select class="input" id="lm-load-profile">${state.data.profiles.filter((p) => !isRadiance(p)).map((p) => `<option value="${esc(p.id)}">${esc(splitName(p.name).join(', '))}</option>`).join('')}</select></div>
              <div class="field"><label class="label" for="lm-admin">Admin key</label>
                <input class="input" id="lm-admin" type="password" autocomplete="off" spellcheck="false" placeholder="admin_key from tabbyAPI/api_tokens.yml"></div>
              <div class="modelpanel__go"><button type="button" class="btn btn--primary" id="lm-load">Load this profile</button><button type="button" class="btn btn--quiet" id="lm-unload">Unload</button></div>
            </div>
            <p class="modelpanel__status" id="lm-load-status" role="status" aria-live="polite"></p>
            <details class="disc"><summary>Request body</summary><pre class="modelpanel__body" id="lm-load-body"></pre></details>
            <p class="field__hint">Sent as <code>POST /v1/model/load</code> with the profile's settings. The admin key stays in this tab's memory. Settings from the launch script's environment (<code>EXL3_*</code>) and <code>memory.sysmem_recurrent_cache</code> stay as the server was started.</p>
          </section>
          <p class="probe-out" id="lm-probe-out" role="status" aria-live="polite" hidden></p>
          <ul class="warnlist" id="lm-warn" hidden></ul>

          <section class="console" aria-label="Usage">
            <div class="console__head">
              <p class="console__scope"><span id="lm-scope"></span></p>
              <p class="fchips" id="lm-active" hidden></p>
              <div class="seg seg--btn" id="lm-window" role="group" aria-label="Time window">${WINDOWS.map((w) => `<button type="button" data-win="${w.id}" aria-pressed="false">${w.label}</button>`).join('')}</div>
            </div>
            <dl class="figs" id="lm-summary"></dl>
          </section>
          <div class="activity-pages" role="group" aria-label="Activity details">
            <button type="button" data-panel="requests" aria-pressed="true">Requests</button>
            <button type="button" data-panel="charts" aria-pressed="false">Charts</button>
            <button type="button" data-panel="breakdown" aria-pressed="false">Models and clients</button>
          </div>
          <div class="charts" id="lm-charts" hidden aria-label="Time series">
              ${ROWS.map((r, i) => `${!i || ROWS[i - 1].grp !== r.grp ? `<div class="chart-group"${r.gpu ? ' id="cg-gpu"' : ''}><span>${esc(r.grp)}</span>${!i ? '<small>Numbers are the latest reading; hover a graph for any moment</small>' : ''}</div>` : ''}<div class="chart-row" id="cr-${r.f}" role="img"><div class="chart-row__k"><span>${esc(r.label)}</span><b class="chart-row__v">—</b><small>${esc(r.unit)}</small></div><div class="chart-row__plot"></div></div>`).join('')}
              <p class="chart-note" id="lm-gpu-note">GPU graphs (VRAM, busy, junction temperature, power) come from the collector. <code>python3 serve/tabby_telemetry.py</code></p>
              <div class="charts__axis" id="lm-axis"></div>
              <div class="charts__cross" id="lm-cross" hidden></div><div class="charts__crosst" id="lm-cross-t" hidden></div>
            </div>
          <div class="breakdown" id="lm-breakdown" hidden></div>

          <section class="log" id="lm-srvrecent" aria-label="Server activity" hidden></section>
          <section class="log" id="lm-requests" aria-labelledby="lm-log-title">
            <div class="log__head">
              <h2 class="h2" id="lm-log-title"><span class="sr-only">Requests </span><span class="log__count" id="lm-log-count"></span></h2>
              <div class="log__filters">
                <label class="sr-only" for="lf-model">Model</label><select class="input input--sm" id="lf-model"></select>
                <label class="sr-only" for="lf-client">Client</label><select class="input input--sm" id="lf-client"></select>
                <label class="sr-only" for="lf-status">Status</label><select class="input input--sm" id="lf-status"><option value="">Any status</option><option value="ok">Succeeded</option><option value="error">Failed</option></select>
                <label class="sr-only" for="lf-run">Run</label><select class="input input--sm" id="lf-run"></select>
              </div>
              <div class="log__acts">
                <a class="btn btn--sm btn--quiet" id="lm-export-jsonl" download="requests-view.jsonl">Export this view</a>
                <a class="btn btn--sm btn--quiet" id="lm-export-csv" download="requests-all.csv">Export all history</a>
                <button type="button" class="btn btn--sm btn--quiet" id="lm-export-json">Export</button>
                <button type="button" class="btn btn--sm btn--quiet" id="lm-clear">Clear</button>
              </div>
            </div>
            <div class="tbl-wrap"><table class="tbl tbl--log">
              <thead><tr><th scope="col">Time</th><th scope="col">Client</th><th scope="col" class="hide-sm">Model</th><th scope="col">Result</th><th scope="col" class="num hide-sm">Prompt</th><th scope="col" class="num">Output</th><th scope="col" class="num hide-sm">First token</th><th scope="col" class="num">Gen <span class="hide-sm">tok/s</span></th><th scope="col" class="num hide-md">Prompt tok/s</th></tr></thead>
              <tbody id="lm-log"></tbody>
            </table></div>
          </section>
        </div>
      </div>`;

    $('#conn-form').addEventListener('submit', (e) => {
      e.preventDefault();
      const b = normalizeBase($('#conn-url').value);
      if (!b) { live.status = 'idle'; live.detail = 'Enter an http:// or https:// address.'; renderLiveFrame(); $('#conn-url').focus(); return; }
      stopStream();
      resetSessionUi();
      live.base = b;
      $('#conn-url').value = b;
      live.key = $('#conn-key').value.trim();
      live.remember = $('#conn-remember').checked;
      live.editing = false;
      live.dir = { samples: [], prev: null, srv: null };
      live.col = { status: null, health: null, summary: null, logs: [], series: null, gpu: null, es: null };
      saveConn();
      probeServer();
    });
    $('#conn-remember').addEventListener('change', (e) => { live.remember = e.target.checked; live.key = $('#conn-key').value.trim(); saveConn(); });
    // A key typed for one server is never sent to another: changing the address empties the field
    // (typing the original address back restores it).
    $('#conn-url').addEventListener('input', (e) => {
      const keyEl = $('#conn-key');
      const same = normalizeBase(e.target.value) === live.keyFor;
      if (!same && keyEl.value && keyEl.value === live.key) { keyEl.value = ''; keyEl.placeholder = `Key for ${live.keyFor} cleared; enter this server's key`; }
      else if (same && !keyEl.value && live.key) { keyEl.value = live.key; keyEl.placeholder = 'Blank if auth is off'; }
    });
    $('#lm-model-btn').addEventListener('click', (e) => {
      const panel = $('#lm-model');
      panel.hidden = !panel.hidden;
      e.currentTarget.setAttribute('aria-expanded', String(!panel.hidden));
      if (!panel.hidden) {
        const prof = profileForCard(live.card);
        const sel = $('#lm-load-profile');
        if (live.pendingLoad) { sel.value = live.pendingLoad; live.pendingLoad = null; }
        else if (prof.length) sel.value = prof[0].id;
        else if (state.heroId && [...sel.options].some((o) => o.value === state.heroId)) sel.value = state.heroId;
        renderModelPanel();
      }
    });
    $('#lm-load-profile').addEventListener('change', renderModelPanel);
    $('#lm-load').addEventListener('click', modelLoad);
    $('#lm-unload').addEventListener('click', modelUnload);
    $('#conn-edit').addEventListener('click', () => { live.editing = !live.editing; renderLiveFrame(); if (live.editing) $('#conn-url').focus(); });
    $('#conn-off').addEventListener('click', () => {
      live.gen += 1;
      if (live.run) live.run.ctrl.abort();
      live.auto = false;
      live.card = null;
      live.editing = false;
      resetSessionUi();
      saveConn();
      setConn('idle', '');
    });
    $('#view-live').addEventListener('click', (e) => {
      const pb = e.target.closest('[data-probe]');
      if (pb) { if (live.run) live.run.ctrl.abort(); else runProbe(pb.dataset.probe); return; }
      const wb = e.target.closest('[data-win]');
      if (wb) { live.window = wb.dataset.win; saveConn(); renderLiveFrame(); clearTimeout(live.loopT); startLoop(); if (live.mode === 'direct') renderLiveData(); return; }
      if (e.target.closest('[data-clear-filters]')) {
        live.filters = { model: '', client: '', status: '', run_id: '' };
        ['model', 'client', 'status', 'run'].forEach((k) => { const el = $(`#lf-${k}`); if (el) el.value = ''; });
        renderScope();
        if (live.mode === 'collector') { clearTimeout(live.loopT); collectorTick(); } else renderLiveData();
        return;
      }
      const panel = e.target.closest('[data-panel]');
      if (panel) {
        for (const button of $$('[data-panel]')) {
          button.setAttribute('aria-pressed', String(panel === button));
          $('#lm-' + button.dataset.panel).hidden = button !== panel;
        }
        renderServerRecent();
        paintCharts();
        return;
      }
      const rb = e.target.closest('[data-row]');
      if (rb) { const id = rb.dataset.row; if (live.openRows.has(id)) live.openRows.delete(id); else live.openRows.add(id); renderLog(records()); return; }
    });
    [['model', 'model'], ['client', 'client'], ['status', 'status'], ['run', 'run_id']].forEach(([id, k]) => $(`#lf-${id}`).addEventListener('change', (e) => { live.filters[k] = e.target.value; renderScope(); if (live.mode === 'collector') { clearTimeout(live.loopT); collectorTick(); } else renderLiveData(); }));
    $('#lm-export-json').addEventListener('click', () => {
      const rows = records();
      const payload = { exported_at: new Date().toISOString(), endpoint: live.base, model: live.card ? live.card.id : null, window: win().label, filters: scopeParams(), summary: summaryFromRecords(rows), requests: rows };
      download(`exl3-rdna4-probes-${new Date().toISOString().slice(0, 19).replace(/[:T]/g, '-')}.json`, `${JSON.stringify(payload, null, 2)}\n`);
    });
    $('#lm-clear').addEventListener('click', () => { live.probes = []; storageSet(LS_PROBES, []); renderLiveData(); toast('Probe log cleared'); });
    if (managed) {
      for (const id of ['lm-srv','lm-model-btn','conn-edit','conn-off']) $('#' + id).hidden = true;
      $('.srvbar').hidden = demo;
      $('#lm-gpu-note').textContent = 'GPU readings are unavailable. Check the driver and GPU access in Health.';
      $('#lm-connect').hidden = true;
    }
    wireCrosshair();
    renderConnStrip();
    renderLiveFrame();
    // Only reconnect by itself when the reader connected successfully before; a first visit sends nothing.
    if (live.auto) probeServer();
  }

  window.addEventListener('resize', () => { if (state.view === 'live' && live.status === 'online') paintCharts(); });

  const LS_SETUP = managed ? 'rdna4-lab:clients:v1' : 'exl3-rdna4:harness:v1';
  const KEY_ENV = 'TABBY_API_KEY';
  const VSTAT = {
    local: 'Tested with a working config',
    source: 'Matches the docs and source',
    best: 'Untested here',
  };
  const setup = { baseTouched: false, keyTouched: false, target: 'tabby', profileId: null, base: '', keyMode: 'env', maxOut: 32768, effort: null, harness: 'pi', checks: null, checking: false, ctrl: null };

  function setupProfile() {
    const d = state.data;
    const current = session.active?.state === 'ready' ? session.active.id : session.system?.recommendation?.profile_id;
    const family = session.models?.find(m => m.id === current)?.served_model;
    const matching = d.profiles.filter(p => servingFamilies()[p.family]?.served_model === family);
    return d.profiles.find((p) => p.id === setup.profileId)
      || matching.find(p => p.id === current) || matching.find(p => p.max_seq_len === session.active?.context) || matching[0] || d.profiles.find((p) => p.id === state.heroId) || d.profiles[0];
  }
  function setupCtx() {
    const p = setupProfile();
    const fam = servingFamilies()[p.family] || {};
    const efforts = fam.reasoning_efforts || [];
    const effort = setup.effort != null && (setup.effort === '' || efforts.includes(setup.effort)) ? setup.effort : fam.reasoning_effort_suggested || '';
    const ctx = managed && setup.target === 'collector' && session.active?.state === 'ready' && !setup.profileId
      ? session.active.context || p.max_seq_len : p.max_seq_len;
    const maxOut = Math.max(256, Math.min(setup.maxOut || 32768, ctx));
    const colRoot = collectorRoot();
    const base = setup.target === 'collector' ? `${colRoot}/v1` : `${normalizeBase(setup.base) || normalizeBase(state.data.serving.api_base_default)}/v1`;
    const radiance = isRadiance(p);
    const env = !radiance && setup.keyMode === 'env';
    return {
      p,
      fam,
      base,
      provider: radiance ? 'radiance-rdna4' : 'tabby-rdna4',
      engine: radiance ? 'Radiance' : 'TabbyAPI',
      model: (managed || radiance) && setup.target === 'collector' ? 'exl3-local' : fam.served_model,
      label: `${p.model} ${p.context_label} · RX 9070 XT`,
      ctx,
      maxOut,
      vision: !!p.vision,
      tools: !!p.tools,
      reasoning: !!fam.reasoning,
      effort,
      efforts,
      env,
      exportKey: env ? `export ${KEY_ENV}=$(awk '/^api_key:/{print $2}' tabbyAPI/api_tokens.yml)` : null,
    };
  }

  const json = (o) => JSON.stringify(o, null, 2);
  const tomlStr = (s) => JSON.stringify(String(s));
  const yamlStr = (s) => (/^[\w./:@-]+$/.test(s) && !/^(true|false|null|yes|no|on|off|\d)/i.test(s) ? s : JSON.stringify(String(s)));

  /*
   * Each harness returns { file, code, lang, steps[], notes[], fields[] }.
   *   file   — where the snippet goes (shown, used as the download name)
   *   fields — settings typed into a UI, rendered as a copyable table instead of a file
   * Verification status is per harness (VSTAT) and shown next to its name.
   */
  const HARNESSES = [];
  const keySteps = (c) => (c.exportKey ? [c.exportKey] : []);
  const PI_LEVELS = ['minimal', 'low', 'medium', 'high', 'xhigh', 'max'];
  // Codex only takes OpenAI's effort names; TabbyAPI-only names (off, none) cannot go through it.
  const CODEX_EFFORTS = ['minimal', 'low', 'medium', 'high', 'xhigh'];
  const isQwen = (c) => /^qwen/.test(c.p.family);

  /** One LiteLLM proxy serves both /v1/responses (Codex) and /v1/messages (Claude Code) in front of TabbyAPI. */
  const litellmYaml = (c) => [
    'model_list:',
    '  - model_name: rdna4-local',
    '    litellm_params:',
    `      model: ${yamlStr(`openai/${c.model}`)}`,
    `      api_base: ${yamlStr(c.base)}`,
    `      api_key: ${c.env ? `os.environ/${KEY_ENV}` : 'none'}`,
    '',
  ].join('\n');
  const litellmRun = 'pip install "litellm[proxy]" && litellm --config litellm.yaml --host 127.0.0.1 --port 4000';
  const oaiPanelFields = (c, modelLabel, imgLabel) => [
    ['API Provider', 'OpenAI Compatible'],
    ['Base URL', c.base],
    ['API Key', c.env ? 'key from tabbyAPI/api_tokens.yml' : 'none'],
    [modelLabel, c.model],
    ['Context Window', String(c.ctx)],
    ['Max Output', String(c.maxOut)],
    [imgLabel, c.vision ? 'on' : 'off'],
  ];

  HARNESSES.push(
    {
      id: 'pi',
      name: 'Pi',
      group: 'Coding agents',
      status: 'local',
      ref: 'Pi docs/models-configuration.md (thinkingLevelMap, compat) and a working ~/.pi/agent/models.json',
      render: (c) => {
        const model = {
          id: c.model,
          name: c.label,
          reasoning: c.reasoning,
          ...(c.efforts.length ? { thinkingLevelMap: Object.fromEntries(PI_LEVELS.map((l) => [l, c.efforts.includes(l) ? l : null])) } : {}),
          input: c.vision ? ['text', 'image'] : ['text'],
          contextWindow: c.ctx,
          maxTokens: c.maxOut,
          cost: { input: 0, output: 0, cacheRead: 0, cacheWrite: 0 },
        };
        return {
          lede: `A provider in Pi's model registry. ${c.env ? `<code>apiKey</code> reads <code>$${KEY_ENV}</code> when Pi sends a request` : '<code>apiKey</code> is a placeholder because this server runs without a key'}; <code>thinkingLevelMap</code> offers only the effort names this model's template accepts.`,
          file: '~/.pi/agent/models.json',
          code: json({
            providers: {
              [c.provider]: {
                baseUrl: c.base,
                api: 'openai-completions',
                apiKey: c.env ? `$${KEY_ENV}` : 'none',
                compat: {
                  supportsDeveloperRole: false,
                  supportsReasoningEffort: c.efforts.length > 0,
                  ...(isQwen(c) ? { thinkingFormat: 'qwen' } : {}),
                  maxTokensField: 'max_tokens',
                },
                models: [model],
              },
            },
          }),
          steps: [...keySteps(c), `pi --provider ${c.provider} --model ${c.model}`],
          notes: [
            'Keep any existing providers in the file.',
            ...(c.efforts.length ? ['`/thinking` inside Pi switches between the mapped levels; levels mapped to `null` are hidden.'] : []),
          ],
        };
      },
    },
    {
      id: 'opencode',
      name: 'OpenCode',
      group: 'Coding agents',
      status: 'local',
      ref: 'A working ~/.config/opencode/opencode.jsonc on OpenCode v2.6',
      render: (c) => {
        const eff = c.efforts.filter((e) => e !== 'off' && e !== 'none');
        return {
          lede: `OpenCode 2.x config with the OpenAI-compatible provider package. ${c.env ? 'OpenCode substitutes <code>{env:NAME}</code> when it loads the file.' : 'Auth is off, so <code>apiKey</code> is the placeholder <code>none</code>.'}`,
          file: '~/.config/opencode/opencode.jsonc',
          code: json({
            $schema: 'https://opencode.ai/config.json',
            model: `${c.provider}/${c.model}`,
            providers: {
              [c.provider]: {
                name: `${c.engine} · RX 9070 XT`,
                package: '@opencode-ai/ai/providers/openai-compatible',
                settings: { baseURL: c.base, apiKey: c.env ? `{env:${KEY_ENV}}` : 'none' },
                models: {
                  [c.model]: {
                    name: c.label,
                    modelID: c.model,
                    type: 'chat',
                    capabilities: {
                      tools: c.tools,
                      input: c.vision ? ['text', 'image'] : ['text'],
                      output: ['text'],
                      reasoning: eff.length ? { supported: true, effort: eff, toggle: c.efforts.includes('off') } : { supported: c.reasoning, toggle: false },
                    },
                    compatibility: { reasoningField: 'reasoning_content' },
                    limit: { context: c.ctx, output: c.maxOut },
                  },
                },
              },
            },
          }),
          steps: [...keySteps(c), `opencode models | grep ${c.provider}`, `opencode run -m ${c.provider}/${c.model} "Say hello"`],
          notes: [
            'Top-level `model` makes it the default; remove that line to keep your current default and pick it per session.',
            'OpenCode 1.x used `provider` / `npm: "@ai-sdk/openai-compatible"` / `options` instead of `providers` / `package` / `settings`.',
          ],
        };
      },
    },
    {
      id: 'codex',
      name: 'Codex CLI',
      group: 'Coding agents',
      status: 'best',
      ref: 'codex-cli 0.179 (--profile layers $CODEX_HOME/<name>.config.toml; wire_api "responses" only); TabbyAPI e0a192d8 has no /v1/responses',
      render: (c) => {
        const eff = CODEX_EFFORTS.includes(c.effort) ? c.effort : null;
        return {
          lede: 'This configuration sends Codex Responses requests through a LiteLLM proxy to Chat Completions. The profile file keeps your default config untouched.',
          file: '~/.codex/rdna4.config.toml',
          code: [
            'model_provider = "rdna4"',
            'model = "rdna4-local"',
            `model_context_window = ${c.ctx}`,
            ...(eff ? [`model_reasoning_effort = ${tomlStr(eff)}`] : []),
            '',
            '[model_providers.rdna4]',
            `name = ${tomlStr(`LiteLLM → ${c.engine} (${c.model})`)}`,
            'base_url = "http://127.0.0.1:4000/v1"',
            'wire_api = "responses"',
            '',
          ].join('\n'),
          extra: [{ file: 'litellm.yaml', code: litellmYaml(c) }],
          steps: [...keySteps(c), litellmRun, 'codex -p rdna4'],
          notes: [
            `The proxy forwards \`rdna4-local\` to \`${c.model}\` on ${c.engine}.`,
            ...(c.effort && !eff ? [`Codex cannot send \`${c.effort}\`; it only knows ${CODEX_EFFORTS.join(', ')}.`] : []),
            'Not tested end to end here. Check tool calls with a short task before a long session.',
          ],
        };
      },
    },
    {
      id: 'claude',
      name: 'Claude Code',
      group: 'Coding agents',
      status: 'best',
      ref: 'TabbyAPI e0a192d8 has no /v1/messages; Claude Code reads ANTHROPIC_BASE_URL, ANTHROPIC_AUTH_TOKEN, ANTHROPIC_MODEL',
      render: (c) => ({
        lede: 'This configuration uses the same LiteLLM proxy as Codex to translate Claude Code Messages requests to Chat Completions.',
        file: 'litellm.yaml',
        code: litellmYaml(c),
        steps: [
          ...keySteps(c),
          litellmRun,
          'ANTHROPIC_BASE_URL=http://127.0.0.1:4000 ANTHROPIC_AUTH_TOKEN=local ANTHROPIC_MODEL=rdna4-local ANTHROPIC_DEFAULT_HAIKU_MODEL=rdna4-local claude',
        ],
        notes: [
          `The proxy forwards \`rdna4-local\` to \`${c.model}\` on ${c.engine}.`,
          'Claude Code sends a long system prompt and many tool definitions every turn, so the first prefill is large.',
          'Extended thinking, prompt caching and image blocks depend on the proxy\'s translation. Not tested end to end here.',
        ],
      }),
    },
    {
      id: 'cline',
      name: 'Cline',
      group: 'Editors',
      status: 'best',
      ref: 'docs.cline.bot · OpenAI Compatible provider',
      render: (c) => ({
        lede: `Cline keeps these in its settings panel, not a file. Choose <b>OpenAI Compatible</b> and fill in the values for <code>${esc(c.model)}</code>:`,
        fields: oaiPanelFields(c, 'Model ID', 'Supports Images'),
      }),
    },
    {
      id: 'roo',
      name: 'Roo Code',
      group: 'Editors',
      status: 'best',
      ref: 'docs.roocode.com · OpenAI Compatible provider',
      render: (c) => ({
        lede: `Roo Code keeps these in a provider profile. Choose <b>OpenAI Compatible</b> and fill in the values for <code>${esc(c.model)}</code>:`,
        fields: oaiPanelFields(c, 'Model', 'Image Support'),
        notes: c.effort ? ['Roo\'s own reasoning-effort switch sends OpenAI names; leave it off unless the name exists in this model\'s list above.'] : [],
      }),
    },
    {
      id: 'continue',
      name: 'Continue',
      group: 'Editors',
      status: 'best',
      ref: 'docs.continue.dev · config.yaml',
      render: (c) => ({
        lede: `A model in Continue's local <code>config.yaml</code>. ${c.env ? '<code>${{ secrets.NAME }}</code> reads <code>~/.continue/.env</code>.' : 'Auth is off, so <code>apiKey</code> is the placeholder <code>none</code>.'}`,
        file: '~/.continue/config.yaml',
        code: [
          `name: Local ${c.engine}`,
          'version: 1.0.0',
          'schema: v1',
          'models:',
          `  - name: ${yamlStr(c.label)}`,
          '    provider: openai',
          `    model: ${yamlStr(c.model)}`,
          `    apiBase: ${yamlStr(c.base)}`,
          `    apiKey: ${c.env ? `"\${{ secrets.${KEY_ENV} }}"` : 'none'}`,
          '    roles: [chat, edit, apply]',
          ...([c.tools ? 'tool_use' : null, c.vision ? 'image_input' : null].some(Boolean) ? [`    capabilities: [${[c.tools ? 'tool_use' : null, c.vision ? 'image_input' : null].filter(Boolean).join(', ')}]`] : []),
          '    defaultCompletionOptions:',
          `      contextLength: ${c.ctx}`,
          `      maxTokens: ${c.maxOut}`,
          '',
        ].join('\n'),
        steps: c.env ? [`echo "${KEY_ENV}=$(awk '/^api_key:/{print $2}' tabbyAPI/api_tokens.yml)" >> ~/.continue/.env`] : [],
      }),
    },
    {
      id: 'aider',
      name: 'Aider',
      group: 'Editors',
      status: 'best',
      ref: 'aider.chat · OpenAI-compatible APIs and model metadata',
      render: (c) => ({
        lede: 'Aider reaches OpenAI-compatible servers through the <code>openai/</code> model prefix. The metadata file tells it the real context window.',
        file: '.aider.conf.yml',
        code: [
          `model: ${yamlStr(`openai/${c.model}`)}`,
          `openai-api-base: ${yamlStr(c.base)}`,
          ...(c.env ? [] : ['openai-api-key: none']),
          'model-metadata-file: .aider.model.metadata.json',
          '',
        ].join('\n'),
        extra: [{
          file: '.aider.model.metadata.json',
          code: json({ [`openai/${c.model}`]: { max_input_tokens: c.ctx, max_output_tokens: c.maxOut, input_cost_per_token: 0, output_cost_per_token: 0, litellm_provider: 'openai', mode: 'chat' } }),
        }],
        steps: [...(c.env ? [`export OPENAI_API_KEY=$(awk '/^api_key:/{print $2}' tabbyAPI/api_tokens.yml)`] : []), 'aider'],
      }),
    },
    {
      id: 'openwebui',
      name: 'Open WebUI',
      group: 'Chat apps',
      status: 'source',
      ref: 'serve/open-webui.md',
      render: (c) => ({
        lede: 'Rootless Podman with host networking, so the container reaches the model server on 127.0.0.1. Same command as <code>serve/open-webui.md</code>.',
        fileLabel: 'Shell',
        file: 'open-webui.sh',
        code: [
          'podman run -d --name open-webui --network host --restart unless-stopped \\',
          '  -v open-webui:/app/backend/data \\',
          '  -e HOST=127.0.0.1 -e PORT=3080 \\',
          `  -e OPENAI_API_BASE_URL='${c.base}' \\`,
          `  -e OPENAI_API_KEY=${c.env ? `"$${KEY_ENV}"` : 'none'} \\`,
          '  -e ENABLE_OLLAMA_API=false \\',
          '  -e WEBUI_NAME="EXL3 on 9070 XT" \\',
          '  ghcr.io/open-webui/open-webui:main',
          '',
        ].join('\n'),
        before: keySteps(c),
        notes: [
          `Open http://127.0.0.1:3080, create the admin account and pick \`${c.model}\`.`,
          ...(c.effort ? [`Set \`reasoning_effort\` to \`${c.effort}\` in the model's advanced parameters.`] : []),
        ],
      }),
    },
    {
      id: 't3code',
      name: 'T3 Code',
      group: 'Chat apps',
      status: 'local',
      ref: 'T3 Code provider instances (codex, claudeAgent, opencode, pi …); no raw OpenAI-compatible driver',
      render: (c) => ({
        lede: `T3 Code runs agent harnesses rather than calling model APIs itself. Add <code>${esc(c.model)}</code> to <b>Pi</b> or <b>OpenCode</b> with the tabs above, then pick it in T3 Code's model menu under that provider.`,
        notes: [
          'Pi and OpenCode connect directly. The Codex and Claude Code examples use LiteLLM.',
          'If the model does not show up, refresh the provider\'s model list in T3 Code\'s settings.',
        ],
      }),
    },
    {
      id: 'curl',
      name: 'curl',
      group: 'Code',
      status: 'source',
      ref: 'TabbyAPI e0a192d8 endpoints/OAI (stream_options.include_usage, timings)',
      render: (c) => ({
        lede: 'Stream Chat Completions over HTTP and request token counts with <code>stream_options.include_usage</code>.',
        fileLabel: 'Shell',
        file: 'tabby-curl.sh',
        code: [
          `curl -sN '${c.base}/chat/completions' \\`,
          ...(c.env ? [`  -H "Authorization: Bearer $${KEY_ENV}" \\`] : []),
          "  -H 'Content-Type: application/json' \\",
          `  -d '${JSON.stringify({ model: c.model, messages: [{ role: 'user', content: 'Write a haiku about VRAM.' }], max_tokens: 400, ...(c.effort ? { reasoning_effort: c.effort } : {}), stream: true, stream_options: { include_usage: true } }, null, 2).replace(/\n/g, '\n  ')}'`,
          '',
        ].join('\n'),
        steps: keySteps(c),
      }),
    },
    {
      id: 'python',
      name: 'Python',
      group: 'Code',
      status: 'source',
      ref: 'TabbyAPI e0a192d8 endpoints/OAI; openai-python',
      render: (c) => ({
        lede: 'The <code>openai</code> package with the local server URL: a streamed answer (reasoning arrives in <code>reasoning_content</code>)' + (c.tools ? ', then a tool call.' : '.'),
        file: 'tabby_client.py',
        code: [
          'import json, os',
          'from openai import OpenAI',
          '',
          `client = OpenAI(base_url=${JSON.stringify(c.base)}, api_key=${c.env ? `os.environ[${JSON.stringify(KEY_ENV)}]` : '"none"'})`,
          `MODEL = ${JSON.stringify(c.model)}`,
          '',
          'stream = client.chat.completions.create(',
          '    model=MODEL,',
          '    messages=[{"role": "user", "content": "Write a haiku about VRAM."}],',
          '    max_tokens=400,',
          '    stream=True,',
          '    stream_options={"include_usage": True},',
          ...(c.effort ? [`    extra_body={"reasoning_effort": ${JSON.stringify(c.effort)}},`] : []),
          ')',
          'for chunk in stream:',
          '    delta = chunk.choices[0].delta if chunk.choices else None',
          '    if delta and getattr(delta, "reasoning_content", None):',
          '        print(delta.reasoning_content, end="", flush=True)',
          '    if delta and delta.content:',
          '        print(delta.content, end="", flush=True)',
          '    if chunk.usage:',
          '        print(f"\\n{chunk.usage.completion_tokens} tokens")',
          ...(c.tools ? [
            '',
            'tools = [{"type": "function", "function": {',
            '    "name": "get_weather", "description": "Get the current weather for a city.",',
            '    "parameters": {"type": "object", "properties": {"city": {"type": "string"}}, "required": ["city"]}}}]',
            'r = client.chat.completions.create(model=MODEL, tools=tools, max_tokens=400,',
            '    messages=[{"role": "user", "content": "Weather in Tokyo? Use the tool."}])',
            'call = r.choices[0].message.tool_calls[0]',
            'print(call.function.name, json.loads(call.function.arguments))',
          ] : []),
          '',
        ].join('\n'),
        steps: [...keySteps(c), 'pip install openai && python tabby_client.py'],
      }),
    },
    {
      id: 'typescript',
      name: 'TypeScript',
      group: 'Code',
      status: 'source',
      ref: 'TabbyAPI e0a192d8 endpoints/OAI; openai-node',
      render: (c) => ({
        lede: 'The <code>openai</code> npm package. Extra fields such as <code>reasoning_effort</code> pass straight through to the server.',
        file: 'tabby-client.mts',
        code: [
          "import OpenAI from 'openai';",
          '',
          ...(c.env ? [
            `const apiKey = process.env.${KEY_ENV};`,
            `if (!apiKey) throw new Error('Set ${KEY_ENV} (api_key in tabbyAPI/api_tokens.yml)'); // else the SDK falls back to OPENAI_API_KEY`,
          ] : []),
          `const client = new OpenAI({ baseURL: ${JSON.stringify(c.base)}, apiKey: ${c.env ? 'apiKey' : "'none'"} });`,
          `const model = ${JSON.stringify(c.model)};`,
          '',
          'const stream = await client.chat.completions.create({',
          '  model,',
          "  messages: [{ role: 'user', content: 'Write a haiku about VRAM.' }],",
          '  max_tokens: 400,',
          '  stream: true,',
          '  stream_options: { include_usage: true },',
          ...(c.effort ? [`  reasoning_effort: '${c.effort}' as never, // TabbyAPI takes the names its template knows`] : []),
          '});',
          'for await (const chunk of stream) {',
          "  process.stdout.write(chunk.choices[0]?.delta?.content ?? '');",
          '  if (chunk.usage) console.log(`\\n${chunk.usage.completion_tokens} tokens`);',
          '}',
          '',
        ].join('\n'),
        steps: [...keySteps(c), 'npm i openai && npx tsx tabby-client.mts'],
      }),
    },
  );

  // ── Readiness check ──────────────────────────────────────────────────────
  const CHECK_STATUS = { pass: ['ok', 'Pass'], fail: ['bad', 'Fail'], warn: ['warn', 'Check'], skip: ['skip', 'Skipped'], run: ['skip', 'Running'], stop: ['skip', 'Stopped'] };

  /** What a readiness verdict was computed for; any change makes the old verdict stale. */
  function checksSig() {
    const c = setupCtx();
    return [normalizeBase(c.base), c.env ? 'key' : 'nokey', c.model, c.ctx, c.effort, c.tools ? 'tools' : '', c.maxOut, live.status === 'online' ? `${live.base}|${live.key ? 'k' : ''}|${live.card ? live.card.id : ''}` : 'offline'].join('|');
  }

  async function runReadiness() {
    if (demo || (managed && setup.target !== 'collector')) return;
    if (setup.checking) { if (setup.ctrl) setup.ctrl.abort(); return; }
    setup.checksSig = checksSig();
    const c = setupCtx();
    const base = normalizeBase(c.base);
    setup.checking = true;
    setup.ctrl = new AbortController();
    const signal = setup.ctrl.signal;
    // The Activity's key belongs to Activity's endpoint. Auth off means: send no key at all.
    const sameEndpoint = base === live.base;
    const key = c.env && sameEndpoint ? live.key : '';
    const keyNote = c.env && !sameEndpoint ? ` Connect to ${base} in Activity first; its key is only sent to the endpoint it was entered for.` : '';
    const rows = [];
    const push = (id, label, status, detail) => { if (signal.aborted) return; const r = rows.find((x) => x.id === id); if (r) Object.assign(r, { status, detail }); else rows.push({ id, label, status, detail }); setup.checks = rows; renderChecks(); };
    const skipRest = (ids, why) => ids.forEach(([id, label]) => push(id, label, 'skip', why));
    const later = [['model', 'Profile model loaded'], ['ctx', 'Context window'], ['stream', 'Streaming + usage'], ['tools', 'Tool call'], ['effort', 'reasoning_effort']];
    try {
      push('reach', 'Server reachable', 'run', `GET ${base}/health`);
      const h = await apiFetch('/health', { auth: false, base, signal });
      if (signal.aborted) return;
      if (!h.status) {
        push('reach', 'Server reachable', 'fail', `No response from ${base} (${h.error}). Check that the server is running.${setup.target === 'collector' ? '' : ` If the container blocks browser requests, use the collector at ${collectorRoot()}.`}`);
        skipRest([['auth', 'API key accepted'], ...later], 'server unreachable');
        return;
      }
      push('reach', 'Server reachable', 'pass', `/health in ${Math.round(h.ms)} ms`);

      push('auth', 'API key accepted', 'run', 'GET /v1/models');
      const ms = await apiFetch('/v1/models', { base, key, signal });
      if (signal.aborted) return;
      if (ms.status === 401 || ms.status === 403) {
        push('auth', 'API key accepted', 'fail', !c.env
          ? 'This server wants a key, so configs with API key Off will not work. Set API key to Required.'
          : key ? 'The server rejected the key saved in Activity.' : `The server wants a key.${keyNote || ' Paste it in Activity (it is never taken from the snippets).'}`);
        skipRest(later, 'needs a key');
        return;
      }
      push('auth', c.env ? 'API key accepted' : 'Works without a key', ms.ok ? 'pass' : 'fail', ms.ok ? (key ? 'key accepted' : 'no key needed on this server') : errText(ms));
      if (!ms.ok) { skipRest(later, 'API error'); return; }

      const m = h.json?.models ? ms : await apiFetch('/v1/model', { base, key, signal });
      if (signal.aborted) return;
      const card = h.json?.models ? radianceCard(h, ms) : m.ok ? m.json : null;
      if (!card) {
        push('model', 'Profile model loaded', 'fail', `No model loaded (${errText(m)}). Start it with ${c.p.commands.host || c.p.commands.container}.`);
        skipRest(later.slice(1), 'no model');
        return;
      }
      const same = card.id === c.model || card.id === c.fam.served_model;
      push('model', 'Profile model loaded', same ? 'pass' : 'fail', same ? card.id : `Loaded ${card.id}, this config expects ${c.model}. Start it with ${c.p.commands.host || c.p.commands.container}.`);
      const msl = card.parameters && card.parameters.max_seq_len;
      if (msl == null) push('ctx', 'Context window', 'warn', 'server did not report max_seq_len');
      else push('ctx', 'Context window', msl === c.ctx ? 'pass' : 'warn', msl === c.ctx ? `${fmt(msl)} tokens, as configured` : `server runs ${fmt(msl)} tokens, this profile ${fmt(c.ctx)}. Pick the matching profile or set the context to ${fmt(msl)}.`);
      if (!same) { skipRest(later.slice(2), 'wrong model loaded'); return; }

      const lowEffort = c.efforts.includes('off') ? { reasoning_effort: 'off' } : {};
      push('stream', 'Streaming + usage', 'run', 'POST /v1/chat/completions, stream');
      const s = await streamChat({ model: c.model, max_tokens: 16, temperature: 0, ...lowEffort, messages: [{ role: 'user', content: 'Reply with the single word: ready' }] }, signal, () => {}, base, key);
      if (s.error) push('stream', 'Streaming + usage', 'fail', s.error);
      else if (!s.usage) push('stream', 'Streaming + usage', 'warn', 'streamed, but no usage block came back; token counters in harnesses will be empty');
      else push('stream', 'Streaming + usage', 'pass', `${fmt(s.usage.completion_tokens)} tokens, usage reported, TTFT ${fmt0(s.tFirst - s.t0)} ms`);

      if (!c.tools) push('tools', 'Tool call', 'skip', 'profile has tools off');
      else {
        push('tools', 'Tool call', 'run', 'get_weather');
        const t = await streamChat({ model: c.model, max_tokens: 400, temperature: 0, ...lowEffort, tools: [WEATHER_TOOL], tool_choice: 'auto', messages: [{ role: 'user', content: 'What is the weather in Tokyo right now? Use the tool.' }] }, signal, () => {}, base, key);
        const v = t.error ? { ok: false, why: t.error } : checkToolCall(t);
        push('tools', 'Tool call', v.ok ? 'pass' : 'fail', v.ok ? `${v.call} · finish_reason ${t.finish}` : v.why);
      }

      if (!c.effort) push('effort', 'reasoning_effort', 'skip', c.efforts.length ? 'server default selected' : 'no effort names measured for this model');
      else {
        push('effort', 'reasoning_effort', 'run', c.effort);
        const e = await streamChat({ model: c.model, max_tokens: 8, temperature: 0, reasoning_effort: c.effort, messages: [{ role: 'user', content: 'Say ok.' }] }, signal, () => {}, base, key);
        push('effort', 'reasoning_effort', e.error ? 'fail' : 'pass', e.error ? `${c.effort}: ${e.error}` : `"${c.effort}" accepted`);
      }
    } finally {
      setup.checking = false;
      setup.ctrl = null;
      if (signal.reason === 'reset') setup.checks = null; // profile or endpoint changed mid-run: the rows no longer apply
      else rows.forEach((r) => { if (r.status === 'run') { r.status = 'stop'; r.detail = 'stopped'; } });
      renderChecks();
    }
  }

  // Agents and evals: measure a run through the collector (serve/tabby_telemetry.py).
  HARNESSES.push({
    id: 'measure',
    name: 'Measure a run',
    group: 'Measure',
    status: 'source',
    ref: 'serve/tabby_telemetry.py (tested by serve/test_tabby_telemetry.py)',
    render: (c) => {
      const col = collectorRoot();
      const connected = col === companionOrigin || (live.status === 'online' && live.mode === 'collector');
      const upstream = connected && live.col.status && live.col.status.upstream ? live.col.status.upstream : (normalizeBase(setup.base) || 'http://127.0.0.1:8096');
      const auth = c.env ? ` -H "Authorization: Bearer $${KEY_ENV}"` : '';
      const urlFlag = col === 'http://127.0.0.1:8097' ? '' : ` --url ${col}`;
      const rid = setup.runId || (setup.runId = newRunId());
      return {
        lede: `Send an agent or eval through the collector, then read back exactly what that run used: tokens, speeds, first-token time and GPU peaks, as JSON. Run id <code>${esc(rid)}</code> <button type="button" class="link-btn" data-newrun>New run id</button>${connected ? `. You are connected to a collector at <code>${esc(col)}</code>, so the commands below use it.` : '. Start the collector in its own terminal first; it runs in the foreground.'}`,
        before: [...keySteps(c), ...(connected ? [] : [`python3 serve/tabby_telemetry.py --upstream ${upstream}`])],
        fileLabel: 'Wrap a command that reads OPENAI_BASE_URL (OpenAI SDKs, aider, most eval scripts)',
        file: 'measure-run.sh',
        code: `python3 serve/tabby_telemetry.py run${urlFlag} --run-id ${rid} -- python3 my_eval.py\n`,
        extra: [
          { fileLabel: 'Harnesses with their own config file: point their base URL at the run', file: 'run-base-url.txt', code: `${col}/run/${rid}/v1\n` },
          { fileLabel: 'Or tag any request with headers', file: 'tag-request.sh', code: `curl -s ${col}/v1/chat/completions${auth} \\\n  -H 'X-Run-Id: ${rid}' -H 'X-Client: my-eval' \\\n  -H 'Content-Type: application/json' \\\n  -d '${JSON.stringify({ model: c.model, messages: [{ role: 'user', content: 'Say hi' }], max_tokens: 64 })}'\n` },
          { fileLabel: 'Read the run back', file: 'read-run.sh', code: `python3 serve/tabby_telemetry.py summary${urlFlag} --run-id ${rid}\ncurl -s '${col}/api/logs?run_id=${rid}&format=jsonl'\n` },
        ],
        notes: [
          '`run` prints the run summary as JSON on stdout and exits non-zero if the command fails or nothing was recorded.',
          'The log lives in `~/.local/state/exl3-rdna4/requests.jsonl`, one JSON object per request, without prompt text unless the collector runs with `--log-text`.',
          '`X-Client`, `X-Run-Id` and `X-Tag` are removed before the request reaches the server. Prometheus can scrape `/metrics` on the collector.',
        ],
      };
    },
  });

  function newRunId() {
    const d = new Date();
    const pad = (n) => String(n).padStart(2, '0');
    return `run-${d.getFullYear()}${pad(d.getMonth() + 1)}${pad(d.getDate())}-${pad(d.getHours())}${pad(d.getMinutes())}-${Math.random().toString(36).slice(2, 6)}`;
  }

  function renderChecks() {
    const el = $('#hx-checks');
    if (!el) return;
    const btn = $('#hx-verify');
    if (btn) { btn.textContent = setup.checking ? 'Stop' : setup.checks ? 'Check again' : 'Check server'; btn.classList.toggle('btn--stop', setup.checking); }
    if (setup.checks && !setup.checking && setup.checksSig !== checksSig()) {
      setup.checks = null;
      if (btn) btn.textContent = 'Check server';
    }
    if (!setup.checks) { el.innerHTML = ''; el.hidden = true; return; }
    el.hidden = false;
    const pass = setup.checks.filter((r) => r.status === 'pass').length;
    const bad = setup.checks.filter((r) => r.status === 'fail').length;
    const warn = setup.checks.filter((r) => r.status === 'warn').length;
    const stopped = setup.checks.some((r) => r.status === 'stop');
    const verdict = setup.checking ? 'Checking…'
      : bad ? `<b class="is-bad">${bad} failed</b>, ${pass} passed`
        : stopped ? `<b>Stopped</b>, ${pass} passed`
          : warn ? `<b class="is-warn">Works, ${warn} to check</b>, ${pass} passed`
            : `<b class="is-ok">Ready</b>, all ${pass} checks passed`;
    const openList = setup.checking || bad > 0 || warn > 0 || stopped;
    el.innerHTML = `<details class="checks"${openList ? ' open' : ''}>
      <summary><span role="status">${verdict}</span></summary>
      <ol class="checks__list">${setup.checks.reduce((acc, r) => {
        const prev = acc[acc.length - 1];
        if (r.status === 'skip' && prev && prev.status === 'skip' && prev.detail === r.detail) prev.labels.push(r.label);
        else acc.push({ ...r, labels: [r.label] });
        return acc;
      }, []).map((r) => {
        const [cls, word] = CHECK_STATUS[r.status];
        const label = r.labels.length > 2 ? `${r.labels.length} more checks` : r.labels.join(', ');
        return `<li><span class="status status--${cls}">${word}</span><span class="checks__k">${esc(label)}</span><span class="checks__v">${esc(r.detail || '')}</span></li>`;
      }).join('')}</ol>
    </details>`;
  }

  function codeBlock(code, file, label, primary = true) {
    const name = file ? file.split('/').pop() : 'snippet.txt';
    const worthSaving = /\.(jsonc?|toml|ya?ml|env|py|ts|js)$/.test(name) || (!/\.(sh|txt)$/.test(name) && code.trim().split('\n').length > 3);
    return `<div class="file">
      <div class="file__bar"><span class="file__path">${esc(label || file || 'Snippet')}</span>
        ${worthSaving ? `<button type="button" class="btn btn--sm btn--quiet" data-dl="${esc(name)}" data-dl-text="${esc(code)}" aria-label="Download ${esc(name)}">Download</button>` : ''}
        <button type="button" class="btn btn--sm ${primary ? 'btn--primary' : ''}" data-copy="${esc(code)}" aria-label="Copy ${esc(name)}"><span>Copy</span></button>
      </div>
      <pre class="file__code"><code>${esc(code)}</code></pre>
    </div>`;
  }
  function fieldsTable(fields) {
    return `<table class="kv-table kv-table--copy"><tbody>${fields.map(([k, v]) => `<tr><th scope="row">${esc(k)}</th><td><code>${esc(v)}</code></td><td><button type="button" class="btn btn--sm btn--quiet" data-copy="${esc(String(v))}" aria-label="Copy ${esc(k)}"><span>Copy</span></button></td></tr>`).join('')}</tbody></table>`;
  }
  const TAG = { local: 'tested', source: 'docs', best: 'untested' };

  function renderHarness() {
    const host = $('#hx-pane');
    if (!host) return;
    const h = HARNESSES.find((x) => x.id === setup.harness) || HARNESSES[0];
    const c = setupCtx();
    const out = h.render(c);
    const status = isRadiance(c.p) ? 'best' : h.status;
    // Validated harness examples refer to TabbyAPI. Keep the recipe-specific badges consistent.
    HARNESSES.forEach((item) => {
      const badge = $(`[data-hx="${item.id}"] .tag`);
      const level = isRadiance(c.p) ? 'best' : item.status;
      badge.textContent = TAG[level];
      badge.className = `tag tag--${level}`;
      $(`#hx-pick option[value="${item.id}"]`).textContent = `${item.name} (${TAG[level]})`;
    });
    // The key has to exist before any command that reads it.
    if (c.exportKey && Array.isArray(out.steps) && out.steps.includes(c.exportKey)) {
      out.steps = out.steps.filter((x) => x !== c.exportKey);
      out.before = [c.exportKey, ...(out.before || []).filter((x) => x !== c.exportKey)];
    }
    $$('[data-hx]').forEach((b) => b.setAttribute('aria-pressed', String(b.dataset.hx === h.id)));
    const pick = $('#hx-pick');
    if (pick && pick.value !== h.id) pick.value = h.id;
    host.innerHTML = `<article class="hx" aria-labelledby="hx-title">
      <header class="hx__head">
        <h2 class="hx__title" id="hx-title">${esc(h.name)}</h2>
        <span class="tag tag--${status}" title="${esc(VSTAT[status])}">${esc(TAG[status])}</span>
      </header>
      ${out.lede ? `<p class="hx__lede">${out.lede}</p>` : ''}
      ${out.before && out.before.length ? `<div class="hx__steps"><h3 class="sub">First</h3>${out.before.map((x) => cmdInline(x)).join('')}</div>` : ''}
      ${out.fields ? fieldsTable(out.fields) : ''}
      ${out.code ? codeBlock(out.code, out.file, out.fileLabel) : ''}
      ${(out.extra || []).map((x) => codeBlock(x.code, x.file, x.fileLabel, false)).join('')}
      ${out.steps && out.steps.length ? `<div class="hx__steps"><h3 class="sub">Then run</h3>${out.steps.map((s) => cmdInline(s)).join('')}</div>` : ''}
      ${out.notes && out.notes.length ? `<ul class="notes">${out.notes.map((n) => `<li><span>${inlineCode(n)}</span></li>`).join('')}</ul>` : ''}
      ${isRadiance(c.p) ? sourceLine(c.fam.source) : h.ref ? sourceLine(h.ref) : ''}
    </article>`;
  }

  function renderMismatch() {
    const el = $('#hx-mismatch');
    if (!el) return;
    const c = setupCtx();
    const msl = live.card && live.card.parameters ? live.card.parameters.max_seq_len : null;
    const sameModel = live.card && live.card.id === c.fam.served_model;
    if (live.status !== 'online' || !live.card || (sameModel && (msl == null || msl === c.ctx))) { el.hidden = true; el.innerHTML = ''; return; }
    const prof = profileForCard(live.card);
    el.hidden = false;
    el.innerHTML = sameModel
      ? `<p><b>Your server runs ${esc(live.card.id)} with ${fmt(msl)} tokens of context.</b> This profile expects ${fmt(c.ctx)}, so the context window in these configs would be wrong.</p>`
      : `<p><b>Your server is running ${esc(live.card.id)}</b>${msl ? ` with ${fmt(msl)} tokens of context` : ''}. This config is for ${esc(c.fam.served_model)}.</p>`;
    el.innerHTML += `
<p class="callout__acts">${prof.length && !live.radiance ? `<button type="button" class="btn btn--sm btn--primary" data-use-loaded="${esc(prof[0].id)}">Configure for the loaded model</button>` : ''}${live.radiance || isRadiance(c.p) ? '<a class="btn btn--sm" href="#picker">Switch with a launch command</a>' : `<button type="button" class="btn btn--sm btn--quiet" data-load-in-live="${esc(c.p.id)}">Load this profile in Activity</button>`}<button type="button" class="btn btn--sm btn--quiet" data-keep-planned>Keep this profile</button></p>`;
    if (managed) el.querySelector('.callout__acts').innerHTML =
      '<button type="button" class="btn btn--sm" data-use-loaded="">Follow the running model</button> <a class="btn btn--sm" href="#models">Switch models</a>';
    if (el.dataset.kept === `${c.model}|${c.ctx}|${live.card.id}`) el.hidden = true;
  }

  function renderSetupInputs() {
    const c = setupCtx();
    const sel = $('#hx-profile');
    if (managed) {
      const label = session.active?.state === 'ready' ? 'Running' : 'Suggested';
      const context = c.ctx >= 1048000 ? '1M' : Math.round(c.ctx / 1024) + 'k';
      sel.options[0].textContent = setup.profileId ? 'Follow the running model'
        : [label, splitName(c.p.name)[0], context].join(' · ');
    }
    sel.value = managed ? setup.profileId || '' : c.p.id;
    $('#hx-verify').hidden = demo || (managed && setup.target !== 'collector');
    const eff = $('#hx-effort');
    if (eff) {
      const sig = c.efforts.join('|');
      if (eff.dataset.sig !== sig) { eff.dataset.sig = sig; eff.innerHTML = `<option value="">Server default</option>${c.efforts.map((e) => `<option value="${esc(e)}">${esc(e)}</option>`).join('')}`; }
      eff.value = c.effort;
      eff.disabled = !c.efforts.length;
    }
    const effHint = $('#hx-effort-hint');
    if (effHint) effHint.textContent = c.fam.reasoning_note || '';
    const mx = $('#hx-max');
    if (mx) { mx.max = String(c.ctx); if (root.activeElement !== mx) mx.value = String(c.maxOut); }
    $$('input[name="hx-key"]').forEach((i) => { i.checked = i.value === (c.env ? 'env' : 'none'); i.disabled = isRadiance(c.p) && i.value === 'env'; });
    $$('input[name="hx-target"]').forEach((i) => { i.checked = i.value === setup.target; });
    const base = $('#hx-base');
    if (base && root.activeElement !== base) base.value = c.base;
    base.readOnly = setup.target === 'collector';
    $('#hx-dest').textContent = c.base;
    const cp = $('#hx-colport');
    if (cp) cp.textContent = collectorRoot();
    $('#hx-facts').innerHTML = `${esc(c.model)}, ${fmt(c.ctx)} tokens${c.tools ? `, tools (${esc(c.fam.tool_format)})` : ''}${c.vision ? ', vision' : ''}`;
  }

  function saveSetup() {
    if (demo) return;
    if (demo) return;
    storageSet(LS_SETUP, { baseTouched: setup.baseTouched, profileId: setup.profileId, base: setup.base, keyMode: setup.keyMode, keyTouched: setup.keyTouched, target: setup.target, targetTouched: setup.targetTouched, maxOut: setup.maxOut, effort: setup.effort, harness: setup.harness });
  }

  function renderSetup() {
    if (!$('#hx-pane')) return;
    // Until the reader edits them, the endpoint follows the Live connection and the key follows the launch method.
    const upstream = live.status === 'online' && live.mode === 'collector' && live.col.status && live.col.status.upstream ? normalizeBase(live.col.status.upstream) : null;
    const follow = live.status === 'online' ? (live.mode === 'direct' ? live.base : upstream) : null;
    if (!setup.baseTouched && follow && setup.base !== `${follow}/v1`) setup.base = `${follow}/v1`;
    // Key: a connected server that took a key needs one; otherwise follow the launch method chosen in Models → Recipes.
    if (!setup.keyTouched) setup.keyMode = live.status === 'online' && live.key ? 'env' : (MODE_LABELS[state.filters.mode] || {}).auth === 'none' ? 'none' : 'env';
    if (!setup.targetTouched && live.status === 'online') setup.target = live.mode === 'collector' ? 'collector' : 'tabby';
    if (managed && setup.target === 'collector' && !setup.keyTouched) setup.keyMode = 'none';
    renderSetupInputs();
    renderMismatch();
    renderHarness();
    renderChecks();
  }

  function initSetup() {
    const d = state.data;
    const saved = demo ? null : storageGet(LS_SETUP, null);
    setup.target = 'tabby';
    if (saved && typeof saved === 'object' && !Array.isArray(saved)) {
      if (d.profiles.some((p) => p.id === saved.profileId)) { setup.profileId = saved.profileId; }
      if (saved.baseTouched === true && typeof saved.base === 'string' && normalizeBase(saved.base)) { setup.base = saved.base; setup.baseTouched = true; }
      if (saved.keyTouched === true && (saved.keyMode === 'env' || saved.keyMode === 'none')) { setup.keyMode = saved.keyMode; setup.keyTouched = true; }
      if (saved.targetTouched === true && (saved.target === 'collector' || saved.target === 'tabby')) { setup.target = saved.target; setup.targetTouched = true; }
      if (Number.isInteger(saved.maxOut) && saved.maxOut > 0) setup.maxOut = saved.maxOut;
      if (typeof saved.effort === 'string') setup.effort = saved.effort;
      if (HARNESSES.some((h) => h.id === saved.harness)) setup.harness = saved.harness;
    }
    if (!setup.base) setup.base = managed ? 'http://127.0.0.1:8096/v1' : `${live.base}/v1`;
    const groups = [...new Set(HARNESSES.map((h) => h.group))];
    $('#view-setup').innerHTML = `
      <h1 class="sr-only">Harness setup</h1>
      <div class="split">
        <nav class="split__nav" aria-label="Harnesses">
          <div class="field split__pick"><label class="label" for="hx-pick">Client</label><select class="input" id="hx-pick">${groups.map((g) => `<optgroup label="${esc(g)}">${HARNESSES.filter((h) => h.group === g).map((h) => `<option value="${h.id}">${esc(h.name)} (${TAG[h.status]})</option>`).join('')}</optgroup>`).join('')}</select></div>
          ${groups.map((g) => `<div class="navlist__group"><span class="navlist__label">${esc(g)}</span><ul class="navlist">${HARNESSES.filter((h) => h.group === g).map((h) => `<li><button type="button" class="navlist__btn" data-hx="${h.id}" aria-pressed="false">${esc(h.name)}<span class="tag tag--${h.status}">${TAG[h.status]}</span></button></li>`).join('')}</ul></div>`).join('')}
        </nav>
        <div class="split__main">
          <form class="setupbar" id="hx-form" novalidate>
            <div class="field setupbar__profile"><label class="label" for="hx-profile">Profile</label>
              <select class="input" id="hx-profile">${managed ? '<option value="">Follow the running model</option>' : ''}${d.profiles.map((p) => `<option value="${esc(p.id)}">${esc(splitName(p.name).join(', '))}</option>`).join('')}</select></div>
            <fieldset class="field rg"><legend class="label">Send requests to</legend>
              <div class="seg"><label><input type="radio" name="hx-target" value="tabby"><span>Direct</span></label><label><input type="radio" name="hx-target" value="collector"><span>${managed ? 'RDNA4 Lab' : 'Collector'}</span></label></div></fieldset>
            <fieldset class="field rg"><legend class="label">API key</legend>
              <div class="seg"><label><input type="radio" name="hx-key" value="env"><span>Required</span></label><label><input type="radio" name="hx-key" value="none"><span>Off</span></label></div></fieldset>
            <div class="setupbar__go"><button class="btn" type="button" id="hx-verify">Check server</button></div>
            <p class="setupbar__facts">Serves <span id="hx-facts"></span>. Requests go to <code id="hx-dest"></code></p>
            <details class="disc setupbar__more" id="hx-conn"><summary>Endpoint, output length and reasoning</summary>
              <div class="setupbar__grid">
                <div class="field setupbar__url"><label class="label" for="hx-base">Endpoint</label><input class="input" id="hx-base" type="url" inputmode="url" autocomplete="off" spellcheck="false" aria-describedby="hx-base-hint"></div>
                <div class="field"><label class="label" for="hx-max">Max output tokens</label><input class="input" id="hx-max" type="number" min="256" step="256" inputmode="numeric"></div>
                <div class="field"><label class="label" for="hx-effort">Reasoning effort</label><select class="input" id="hx-effort" aria-describedby="hx-effort-hint"></select></div>
              </div>
              <p class="field__hint" id="hx-base-hint">Localhost, LAN or Tailscale. With the collector selected, requests go to it (<span id="hx-colport">:8097</span>) and it forwards them.</p>
              <p class="field__hint" id="hx-effort-hint"></p>
            </details>
          </form>
          <div class="callout callout--warn" id="hx-mismatch" role="status" hidden></div>
          <div id="hx-checks" class="checks-wrap" hidden></div>
          <div id="hx-pane"></div>
        </div>
      </div>`;

    const form = $('#hx-form');
    form.addEventListener('submit', (e) => e.preventDefault());
    form.addEventListener('change', (e) => {
      const t = e.target;
      if ((t.id === 'hx-profile' || t.id === 'hx-base' || t.name === 'hx-key' || t.name === 'hx-target') && setup.ctrl) setup.ctrl.abort('reset');
      if (t.id === 'hx-profile') { setup.profileId = t.value; setup.effort = null; setup.checks = null; }
      else if (t.name === 'hx-key') { setup.keyMode = t.value; setup.keyTouched = true; setup.checks = null; }
      else if (t.name === 'hx-target') { setup.target = t.value; setup.targetTouched = true; setup.checks = null; }
      else if (t.id === 'hx-effort') setup.effort = t.value;
      else if (t.id === 'hx-max') { const v = Number(t.value); if (Number.isInteger(v) && v > 0) setup.maxOut = v; }
      else if (t.id === 'hx-base') { if (normalizeBase(t.value)) { setup.base = t.value.trim(); setup.baseTouched = true; setup.checks = null; } }
      saveSetup();
      renderSetup();
    });
    $('#hx-base').addEventListener('input', (e) => {
      const ok = !!normalizeBase(e.target.value);
      e.target.setAttribute('aria-invalid', String(!ok));
      if (!ok) return;
      if (setup.ctrl) setup.ctrl.abort('reset');
      setup.checks = null;
      setup.baseTouched = true;
      setup.base = e.target.value.trim();
      saveSetup();
      renderHarness();
      renderChecks();
    });
    $('#hx-max').addEventListener('input', (e) => { const v = Number(e.target.value); if (Number.isInteger(v) && v > 0) { setup.maxOut = v; saveSetup(); renderHarness(); } });
    $('#hx-verify').hidden = demo;
    $('#hx-verify').addEventListener('click', runReadiness);
    $('#hx-pick').addEventListener('change', (e) => { setup.harness = e.target.value; saveSetup(); renderHarness(); });
    $('#view-setup').addEventListener('click', (e) => {
      const b = e.target.closest('[data-hx]');
      if (b) { setup.harness = b.dataset.hx; saveSetup(); renderHarness(); return; }
      const dl = e.target.closest('[data-dl]');
      if (dl) { download(dl.dataset.dl, dl.getAttribute('data-dl-text'), 'text/plain'); return; }
      const use = e.target.closest('[data-use-loaded]');
      if (use) { setup.profileId = use.dataset.useLoaded; setup.effort = null; setup.checks = null; saveSetup(); renderSetup(); return; }
      if (e.target.closest('[data-newrun]')) { setup.runId = newRunId(); renderHarness(); return; }
      const lil = e.target.closest('[data-load-in-live]');
      if (lil) { live.pendingLoad = lil.dataset.loadInLive; location.hash = 'activity'; return; }
      if (e.target.closest('[data-keep-planned]')) { const el = $('#hx-mismatch'); { const k = setupCtx(); el.dataset.kept = `${k.model}|${k.ctx}|${live.card ? live.card.id : ''}`; } el.hidden = true; }
    });
    renderSetup();
  }

  // Recipes → Setup hand-off carries the profile and the launch method's auth.
  root.addEventListener('click', (e) => {
    const model = e.target.closest('[data-library]');
    if (model) { openModel(model.dataset.library); return; }
    const b = e.target.closest('[data-setup-profile]');
    if (!b) return;
    if (setup.ctrl) setup.ctrl.abort('reset');
    setup.profileId = b.dataset.setupProfile;
    setup.effort = null;
    setup.checks = null;
    setup.keyTouched = false;
    saveSetup();
    location.hash = 'setup';
    host.parentElement.scrollTop = 0;
  });

  // Lazy initialization keeps launch independent of the reference dataset.
  let ready, requested, session;
  async function boot() {
    let text = embedded?.textContent;
    if (!text) {
      const response = await fetch(DATA_URL, {cache:'no-cache'});
      if (!response.ok) throw Error('Dataset HTTP ' + response.status);
      text = await response.text();
    }
    state.data = parseWithPrecision(text);
    renderChrome(state.data);
    initPicker();
    initBenchmarks();
    initFixes();
    initLive();
    initSetup();
    $('#load-state').hidden = true;
    if (embedded) {
      const link = $('#footer a');
      link.href = URL.createObjectURL(new Blob([text], {type:'application/json'}));
      link.download = 'recipes.json';
    }
  }

  function activate() {
    const view = requested;
    const changed = view !== state.view;
    state.view = view;
    hideTip();
    for (const id of panels) $(`#view-${id}`).hidden = view !== id;
    $('#footer').hidden = !['picker','benchmarks'].includes(view);
    if (!manualFilters && pickerMode !== session.mode) {
      pickerMode = session.mode;
      state.filters = defaultFilters(filterDefs(state.data), state.data);
      renderPicker();
    }
    if (changed) {
      clearTimeout(live.loopT);
      stopStream();
      if (view === 'live') onLiveShown();
      if (view === 'troubleshoot') renderFixes();
      if (view === 'benchmarks') renderBenchBody();
    }
    if (view === 'setup') {
      if (managed) {
        const model = session.models.find(m => m.id === session.active?.id);
        live.radiance = model?.backend === 'radiance';
        live.card = model && session.active.state === 'ready'
          ? {id:model.served_model, parameters:{max_seq_len:session.active.context}} : null;
      }
      renderSetup();
    }
    if (demo && view === 'live' && !changed) renderDemoActivity();
    if (managed && view === 'live') {
      for (const b of $$('[data-probe]')) {
        if (!live.run) b.disabled = demo || !session.writable || session.offline || session.active?.state !== 'ready';
      }
    }
    requestAnimationFrame(markScrollers);
  }
  const observer = new ResizeObserver(() => {
    if (host.hidden || !state.data) return;
    if (host.clientWidth > 760 && $('#rig')) $('#rig').open = true;
    if (state.view === 'benchmarks') drawCharts($('#view-benchmarks'));
    if (state.view === 'live' && live.status === 'online') paintCharts();
    markScrollers();
  });
  observer.observe(host);
  return {
    show(view, app) {
      requested = view;
      session = app;
      if (!view && !ready) return;
      ready ??= boot();
      ready.then(activate).catch(error => {
        $('#load-state').hidden = false;
        $('#load-state').textContent = 'Could not load this view. ' + error.message;
      });
    }
  };
}
