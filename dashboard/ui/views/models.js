import { esc, gb, number, mutate, button, icon } from '../elements.js';

const names = {
  'qwen4-1m': 'Qwen4 35B · 1M',
  'glimmer-256k': 'Muse-Glimmer 1.5',
  'glimmer-128k': 'Muse-Glimmer 1.5 · 3.5bpw',
  'nemochonk-256k': 'NemoChonk 95B'
};
export const modelName = m => names[m?.id] || m?.name || m?.id;
const modes = {desktop:'Desktop headroom', full_gpu:'Full GPU'};
const pick = s => s.models.find(m => m.id === s.system.recommendation?.profile_id) || s.models.find(m => m.recommended);
const welcome = s => !s.system.onboarding_complete && !s.browse && s.active?.state !== 'ready';

function context(m) {
  return m.context >= 1048000 ? '1M'
    : typeof m.context === 'string' && /[km]$/i.test(m.context) ? m.context
    : m.context ? Math.round(m.context / 1024) + 'k' : m.advanced?.CTX;
}
function specs(m) {
  return [context(m), m.vision && 'Vision', m.tools && 'Tools'].filter(Boolean).join(' · ');
}
function size(m) {
  return m.downloaded ? 'Downloaded' : m.disk_gb > 0 ? gb(m.disk_gb) + ' saved' : gb(m.download_gb);
}
export const canUseFullGpu = m => m.fit === 'none' && ['good', 'tight'].includes(m.modes?.full_gpu?.fit);
function action(s, m, selected, first = false) {
  const running = s.active?.state === 'ready';
  const current = running && s.active.id === m.id;
  const switching = current && s.active.mode && s.active.mode !== s.mode && m.modes?.[s.mode] && m.fit !== 'none';
  if (current && !switching) {
    const chat = s.apps.find(app => app.id === 'open-webui');
    if (chat?.actions?.includes('open') && chat.url) return button('open', 'Open Chat', chat.id, 'primary');
    const step = chat?.actions?.find(a => ['start', 'install'].includes(a));
    return step ? mutate('chat', step === 'start' ? 'Start chat' : 'Install chat', chat.id, 'primary')
      : '<a class="button primary" href="#apps">Set up chat</a>';
  }
  if (s.system.blockers?.length) return '<a class="button" href="#settings">Health</a>';
  if (m.fit === 'none') return button('requirements', 'Requirements', m.id);
  if (switching) return `<button type="button" class="primary" data-action="start" data-id="${esc(m.id)}" data-write disabled
    aria-label="Switch to ${modes[s.mode]}">Switch<span class="switch-target"> to ${s.mode === 'desktop' ? 'Desktop' : 'Full GPU'}</span></button>`;
  if (s.active?.id === m.id && ['starting', 'stopping'].includes(s.active.state)) return '<button disabled>Wait…</button>';
  const label = m.downloaded ? (running ? 'Switch' : 'Start') : first ? 'Download & Start' : m.disk_gb > 0 ? 'Resume' : 'Download';
  return mutate(m.downloaded || first ? 'start' : 'download', label, m.id, selected && !running ? 'primary' : '');
}
const fitLabels = {good:'Good fit', tight:'Tight fit', none:'Blocked'};
const slotCount = n => n ? n + (n === 1 ? ' slot' : ' slots') : '';
const measured = m => m.speed_tps ? number(m.speed_tps, 0) + ' tok/s' : 'Unmeasured';

function ablationControl(m, running, active) {
  const enabled = active?.ablation;
  if (!m.ablation_profile || (!running && m.fit === 'none')) return '';
  if (m.ablation_profile === 'qwen4-radiance') {
    if (running && active.control_vector) {
      return `<div class="line"><strong>Qwen4 vector loaded</strong>
        ${mutate('ablation', 'Restart without vector', m.id)}</div><p>Per-request projection is available. Use <code>qwen4-35b-a3b:edited</code> or send <code>"control_vector": true</code>. The base model stays stock.</p>`;
    }
    const label = running ? 'Restart with vector' : m.downloaded ? 'Start with vector' : 'Download & start with vector';
    return `<div class="line"><strong>Qwen4 control vector</strong>
      ${mutate('ablation', label, m.id)}</div><p>Loads your local GGUF for optional per-request projection.</p>`;
  }
  if (running && enabled == null) return '';
  if (running && active.live_ablation) {
    return `<div class="line"><strong>Runtime ablation · ${enabled ? 'On' : 'Off'}</strong>
      ${mutate('ablation', enabled ? 'Turn off' : 'Turn on', m.id)}</div>
      <p>Changes all clients without restarting. Finish any active requests first.</p>`;
  }
  const label = running ? (enabled ? 'Restart in stock mode' : 'Restart with ablation') : m.downloaded ? 'Start with ablation' : 'Download & start with ablation';
  const hint = enabled ? 'Ablation is active. Restart to turn it off.' :
    m.ablation_profile === 'qwen4' ? 'Uses your local Qwen4 residual profile. You can switch back while the server is running.' :
    'Optional 7 MB edit from OpenUncensored. Both quants share it. You can switch back while the server is running.';
  return `<div class="line"><strong>Runtime ablation</strong>
    ${mutate('ablation', label, m.id)}</div><p>${hint}</p>`;
}

function recipeDetails(m, selected, running, active) {
  // These are launch presets. A running model may have been started with custom settings.
  const columns = Object.entries(modes).filter(([key]) => m.modes?.[key]);
  const cells = value => columns.map(([key]) => {
    const data = m.modes[key];
    return `<td>${esc(data.supported === false ? '—' : value(data) ?? '—')}</td>`;
  }).join('');
  const specs = [
    ['Context', context], ['Slots', r => r.slots],
    ['Free RAM needed', r => r.free_ram_gib == null ? null : r.free_ram_gib + ' GiB'],
    ['VRAM for other apps', r => r.max_held_mib == null ? null : number(r.max_held_mib,0) + ' MiB'],
    ['Drafting', r => ({mtp:'MTP',dflash2:'DFlash2'})[r.draft] || r.draft],
    ['Decode', measured]
  ];
  if (columns.some(([key]) => m.modes[key].env?.SPLIT)) specs.splice(4, 0, ['Experts in RAM per layer', r => r.env?.SPLIT]);
  const features = [m.min_ram_gb && gb(m.min_ram_gb) + ' system RAM', m.vision && 'Vision',
    m.tools && 'Tool calls', m.backend === 'radiance' && 'Local SSD', m.downloaded && m.disk_gb > 0 && gb(m.disk_gb) + ' on disk'];
  return `<div class="recipe">
    <strong>${esc(m.served_model)}</strong>
    <p>${esc(features.filter(Boolean).join(' · '))}</p>
    <table aria-label="Launch presets">
      <thead><tr><th scope="col">Preset</th>${columns.map(([key,label]) =>
        `<th scope="col" class="${key === selected ? 'chosen' : ''}">${label}</th>`).join('')}</tr></thead>
      <tbody>
        <tr><th scope="row">Fit</th>${columns.map(([key]) => {
          const r = m.modes[key];
          return `<td class="fit ${esc(r.fit)}">${r.supported === false ? 'Unavailable' : fitLabels[r.fit]}</td>`;
        }).join('')}</tr>
        ${specs.map(([label,value]) => `<tr><th scope="row">${label}</th>${cells(value)}</tr>`).join('')}</tbody>
    </table>
    <p>${modes[selected]} · ${fitLabels[m.fit]} — ${esc(m.fit_reason || m.note)}</p>
    ${ablationControl(m, running, active)}
  </div>`;
}

function row(s, m, featured) {
  const running = s.active?.state === 'ready' && s.active.id === m.id;
  const selected = featured === m && m.fit !== 'none' && s.active?.state !== 'ready';
  const mark = m.id.startsWith('glimmer') ? 'glimmer' : m.id.startsWith('qwen') ? 'qwen'
    : m.id.startsWith('inkling') ? 'inkling' : m.id.startsWith('nemochonk') || m.id.startsWith('breadchonk') ? 'nemo' : 'models';
  const subtitle = (running
    ? [context(s.active), slotCount(s.active.slots), modes[s.active.mode] || 'Preset unknown', s.active.ablation && 'Ablation on', s.active.control_vector && 'Vector loaded']
    : [context(m), slotCount(m.slots), m.fit !== 'none' && measured(m)]).filter(Boolean).join(' · ');
  const status = running ? '' : [selected && 'Recommended', canUseFullGpu(m) ? 'Full GPU only' : m.fit !== 'good' && fitLabels[m.fit]].filter(Boolean).join(' · ');
  return `<div class="model${running ? ' running' : ''}">
    <details id="recipe-${esc(m.id)}">
      <summary>
        <span class="family ${mark}">${icon(mark)}</span>
        <span class="description">
          <span class="identity"><strong>${esc(modelName(m))}</strong>
            ${status ? `<span class="fit ${canUseFullGpu(m) ? 'tight' : esc(m.fit)}">${esc(status)}</span>` : ''}${icon('chevron')}
          </span>
          <span class="spec">${esc(subtitle)}</span>
        </span>
      </summary>
      ${recipeDetails(m, s.mode, running, running ? s.active : null)}
    </details>
    <div class="actions" role="group" aria-label="${esc(modelName(m))}">${!m.downloaded && !running ? `<span class="size">${esc(size(m))}</span>` : ''}
      ${running ? mutate('stop','Stop','','inline-stop') : ''}${action(s, m, selected)}</div>
  </div>`;
}

function onboarding(s) {
  const m = pick(s);
  const { gpu, ram, storage, engine, blockers, recommendation } = s.system;
  const ready = m && m.fit !== 'none' && (m.modes || recommendation?.fit !== 'none') && !blockers?.length;
  const hardware = [
    [gpu.supported, gpu.name?.replace(/^(AMD )?Radeon /, '') || 'GPU'],
    [ram.total_gib > 0, gb(ram.class_gb || ram.total_gib)],
    [storage.writable, (storage.kind || 'Disk').toUpperCase() + ' ' + gb(storage.free_gb)],
    [engine.ready, engine.selected?.replace(/^./, c => c.toUpperCase()) || 'Container engine']
  ];
  return `<section class="welcome">
    <img src="./ui/nemo.png" class="welcome-cat" width="109" height="72" alt="">
    <h2>${ready ? 'Your first model' : 'Check your setup'}</h2>
    <ul class="checks">${hardware.map(([ok, text]) => `<li>
      <span class="sr">${ok ? 'Ready' : 'Check'}</span>${icon(ok ? 'check' : 'close')}${esc(text)}</li>`).join('')}</ul>
    <div class="recommendation">
      ${ready ? `${icon('models')}<div><strong>${esc(modelName(m))}</strong>
        <div class="spec">${esc(specs(m))} · ${size(m)}</div>
        <div class="spec">${modes[s.mode]} · <span class="fit ${esc(m.fit)}">${fitLabels[m.fit]}</span></div></div>
        ${action(s, m, true, true)}`
      : `<div>${esc(blockers?.[0]?.title || m?.fit_reason || recommendation?.reasons?.join(' ') || 'No compatible profile found.')}</div>
        <div class="actions">${button('refresh', 'Check again')}<a class="button primary" href="#settings">View health</a></div>`}
    </div>
    ${ready && (m.fit_reason || m.note) ? `<p class="fit-note">${esc(m.fit_reason || m.note)}</p>` : ''}
    <div class="actions">${mutate('folder', 'Change folder', '', 'quiet')}<span>·</span>${button('browse', 'Browse all models', '', 'quiet')}</div>
  </section>`;
}
export function modelTools(s) {
  return `<div class="segments" role="group" aria-label="Preview GPU presets">${Object.entries(modes).map(([key, label]) =>
    `<button data-action="mode" data-id="${key}" aria-pressed="${s.mode === key}">${icon(key === 'desktop' ? 'screen' : 'bolt')}${label}</button>`).join('')}</div>`;
}
export function models(s) {
  if (welcome(s)) return onboarding(s);
  const featured = pick(s);
  const order = ['nemochonk-256k', 'glimmer-256k', 'glimmer-128k', 'qwen38-96k', 'inkling-128k', 'qwen4-256k', 'qwen4-1m'];
  const rank = m => { const i = order.indexOf(m.id); return i < 0 ? 99 : i; };
  const main = [...s.models].sort((a, b) => Number(b === featured) - Number(a === featured) || rank(a) - rank(b));
  const running = main.filter(m => s.active?.state === 'ready' && m.id === s.active.id);
  const other = main.filter(m => !running.includes(m));
  const section = (label, items, count = true) => items.length ? `<section class="library">
    <h2>${label}${count ? ` <span>${items.length}</span>` : ''}</h2>
    ${items.map(m => row(s, m, featured)).join('')}
  </section>` : '';
  const changed = running.length && s.active.mode && s.active.mode !== s.mode;
  return `${s.active?.error ? '<p class="notice">' + esc(s.active.error.message || s.active.error) + '</p>' : ''}
    ${changed ? `<p class="mode-change">Previewing ${esc(modes[s.mode])}. ${esc(modelName(running[0]))} is still running in ${esc(modes[s.active.mode])}.</p>` : ''}
    ${section('Running', running, false)}
    ${section('Downloaded', other.filter(m => m.downloaded))}
    ${section('Available to download', other.filter(m => !m.downloaded))}
    ${!main.length ? '<p>No profiles available. <a href="#settings">Check health</a></p>' : ''}`;
}
