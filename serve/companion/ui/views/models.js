import { esc, gb, number, mutate, button, badge, icon } from '../elements.js';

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

function specs(m) {
  const context = m.context >= 900000 || m.id.includes('1m') ? '1M'
    : typeof m.context === 'string' && /[km]$/i.test(m.context) ? m.context
    : m.context ? Math.round(m.context / 1024) + 'k' : m.advanced?.CTX;
  return [context, m.vision && 'Vision', m.tools && 'Tools'].filter(Boolean).join(' · ');
}
function size(m) {
  return m.downloaded ? 'Downloaded' : m.disk_gb > 0 ? gb(m.disk_gb) + ' saved' : gb(m.download_gb);
}
function action(s, m, selected, first = false) {
  const running = s.active?.state === 'ready';
  const current = running && s.active.id === m.id;
  const switching = current && s.active.mode && s.active.mode !== s.mode && m.modes?.[s.mode];
  if (current && !switching) {
    const chat = s.apps.find(app => app.id === 'open-webui');
    if (chat?.actions?.includes('open') && chat.url) return button('open', 'Open Chat', chat.id, 'primary');
    const step = chat?.actions?.find(a => ['start', 'install'].includes(a));
    return step ? mutate('chat', step === 'start' ? 'Start chat' : 'Install chat', chat.id, 'primary')
      : '<a class="button primary" href="#apps">Set up chat</a>';
  }
  if (s.system.blockers?.length) return '<a class="button" href="#settings">Health</a>';
  if (m.fit === 'none') return button('requirements', 'Requirements', m.id);
  if (switching) return mutate('start', s.mode === 'desktop' ? 'Switch to Desktop' : 'Switch to Full GPU', m.id, 'primary');
  if (s.active?.id === m.id && ['starting', 'stopping'].includes(s.active.state)) return '<button disabled>Wait…</button>';
  const label = m.downloaded ? (running ? 'Switch' : 'Start') : first ? 'Download & Start' : m.disk_gb > 0 ? 'Resume' : 'Download';
  return mutate(m.downloaded || first ? 'start' : 'download', label, m.id, selected && !running ? 'primary' : '');
}
function row(s, m, featured) {
  const running = s.active?.state === 'ready' && s.active.id === m.id;
  const selected = featured === m && m.fit !== 'none';
  const fit = {good:'Good fit', tight:'Tight', none:'Blocked'}[m.fit];
  const tone = m.fit === 'none' ? 'bad' : m.fit === 'tight' ? 'warn' : 'ok';
  const label = running ? 'Running' : selected && m.fit === 'good' ? 'Recommended' : fit;
  const slots = m.slots && m.slots + (m.slots === 1 ? ' slot' : ' slots');
  const note = [m.note, m.fit_reason !== m.note && m.fit_reason, slots].filter(Boolean).join(' · ');
  return `<div role="group" aria-label="${esc(modelName(m))}" title="${esc(note)}" class="model row${running ? ' running' : ''}">
    <div class="identity">
      <span class="dot ${tone}" aria-hidden="true"></span><strong>${esc(modelName(m))}</strong>${badge(label)}
      ${running && m.fit !== 'good' ? badge(fit) : label !== fit ? '<span class="sr">' + esc(fit) + '</span>' : ''}
      ${note ? '<span class="sr">' + esc(note) + '</span>' : ''}
    </div>
    <span class="spec mono">${esc(specs(m))}</span>
    <span class="size mono">${size(m)}${m.speed_tps ? ' · ' + number(m.speed_tps, 0) + ' t/s' : ''}</span>
    <div class="actions">${action(s, m, selected)}</div>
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
    <h2>${ready ? 'Your first model' : 'Check your setup'}</h2>
    <ul class="checks">${hardware.map(([ok, text]) => `<li>
      <span class="sr">${ok ? 'Ready' : 'Check'}</span>${icon(ok ? 'check' : 'close')}${esc(text)}</li>`).join('')}</ul>
    <div class="recommendation">
      ${ready ? `${icon('models')}<div><strong>${esc(modelName(m))}</strong>
        <div class="mono">${esc(specs(m))} · ${size(m)}</div></div>
        ${action(s, m, true, true)}`
      : `<div>${esc(blockers?.[0]?.title || m?.fit_reason || recommendation?.reasons?.join(' ') || 'No compatible profile found.')}</div>
        <div class="actions">${button('refresh', 'Check again')}<a class="button primary" href="#settings">View health</a></div>`}
    </div>
    <div class="actions">${mutate('folder', 'Change folder', '', 'quiet')}<span>·</span>${button('browse', 'Browse all models', '', 'quiet')}</div>
  </section>`;
}
export function modelTools(s) {
  return `<div class="segments" role="group" aria-label="Model recipe">${Object.entries(modes).map(([key, label]) =>
    `<button data-action="mode" data-id="${key}" aria-pressed="${s.mode === key}">${label}</button>`).join('')}</div>`;
}
export function models(s) {
  if (welcome(s)) return onboarding(s);
  const featured = pick(s);
  const order = ['nemochonk-256k', 'glimmer-256k', 'glimmer-128k', 'qwen38-96k', 'inkling-128k', 'qwen4-256k', 'qwen4-1m'];
  const rank = m => { const i = order.indexOf(m.id); return i < 0 ? 99 : i; };
  const main = [...s.models].sort((a, b) => Number(b === featured) - Number(a === featured) || rank(a) - rank(b));
  return `${s.active?.error ? '<p class="notice">' + esc(s.active.error.message || s.active.error) + '</p>' : ''}
    <div class="model headings"><span>Model</span><span>Capabilities</span><span>Size · Speed</span></div>
    ${main.map(m => row(s, m, featured)).join('')}
    ${!main.length ? '<p>No profiles available. <a href="#settings">Check health</a></p>' : ''}`;
}
