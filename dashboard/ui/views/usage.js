import { $, button, mutate, number, duration, esc, icon } from '../elements.js';
import { modelName } from './models.js';
import { appName } from './apps.js';

const compact = new Intl.NumberFormat('en-US', {notation:'compact', maximumFractionDigits:0});
const chart = $('#chart');
const bars = Array.from({length:12}, (_, i) => {
  const bar = document.createElement('span');
  bar.tabIndex = i ? -1 : 0;
  bar.setAttribute('role','link');
  bar.append(document.createElement('i'));
  chart.append(bar);
  return bar;
});
chart.addEventListener('keydown', event => {
  if (event.key === 'Enter' || event.key === ' ') {
    event.preventDefault();
    $('#activity-link').click();
    return;
  }
  if (event.key === 'Escape') chart.classList.add('dismissed');
  const offset = {ArrowLeft:-1, ArrowRight:1}[event.key];
  if (!offset) return;
  event.preventDefault();
  const next = bars[(bars.indexOf(event.target) + offset + bars.length) % bars.length];
  event.target.tabIndex = -1;
  next.tabIndex = 0;
  next.focus();
});
for (const event of ['focusin','pointerover']) chart.addEventListener(event, () => chart.classList.remove('dismissed'));

// Leave focused controls in place across telemetry samples and visibility changes.
function update(selector, markup) {
  const el = $(selector);
  if (el.dataset.markup === markup) return;
  el.dataset.markup = markup;
  el.innerHTML = markup;
}
export function shortcuts(s) {
  const icons = {'open-webui':'chat', executor:'terminal', searxng:'search'};
  const links = s.apps.filter(a => a.url && a.actions?.includes('open')).map(a =>
    `<button class="shortcut" data-action="open" data-id="${esc(a.id)}">${icon(icons[a.id] || 'apps')}
      ${esc(appName(a))}${icon('external')}</button>`);
  $('#shortcuts').hidden = !links.length;
  update('#links', links.join(''));
}
export function usage(s) {
  const {state, speed = {}, hour = {}, server = {}, gpu, model} = s.bar;
  const failing = s.bar.failing && s.active?.state === 'ready';
  const live = state === 'generating';
  const reading = state === 'reading';
  const on = s.active?.state === 'ready';
  const name = on ? modelName(model || s.models.find(m => m.id === s.active.id) || s.active)
    : ({starting:'Starting…',stopping:'Stopping…',failed:s.active?.error?.code === 'server_exited' ? 'Model stopped' : 'Start failed'}[s.active?.state] || 'Server off');
  $('#model-name').textContent = failing ? name + ' isn’t answering' : name;
  $('#model-name').title = failing ? 'The last requests to ' + name + ' all failed. It may have run out of graphics memory: close apps that use the GPU, then restart it.' : name;
  $('#server-state').className = 'dot ' + (failing ? 'bad' : on ? 'ok' : state === 'error' ? 'bad' : state === 'loading' ? 'warn' : '');
  $('#server-state').title = failing ? 'Not answering' : state || 'Off';
  const rate = live ? speed.now_tps : speed.last_tps;
  $('#speed').textContent = failing ? 'Close apps that use the GPU, then restart it' : !on ? '—' : reading ? 'Reading' + (speed.prefill_pct == null ? '' : ' ' + number(speed.prefill_pct, 0) + '%')
    : rate == null ? '—' : number(rate, 0) + ' tok/s';
  $('#speed').classList.toggle('live', live || reading);
  $('#speed').title = failing ? '' : live ? 'Generating' : reading ? 'Reading prompt' : on ? 'Last generation' : 'Off';
  $('#phase').textContent = failing ? 'Recovery' : reading ? 'Prompt' : live ? 'Generating' : 'Last generation';
  $('#compact-speed').textContent = !on ? '' : failing ? 'Check GPU' : $('#speed').textContent;
  $('#requests').textContent = hour.requests == null ? '' : number(hour.requests,0) + (hour.requests === 1 ? ' request' : ' requests');
  $('#totals').textContent = hour.tokens == null ? '—' : compact.format(hour.tokens).replace('K','k') + ' tokens';
  $('#totals').title = number(hour.read) + ' read · ' + number(hour.generated) + ' generated';
  const buckets = hour.buckets || [];
  const peak = Math.max(1, ...buckets);
  bars.forEach((bar,i) => {
    const label = `${60 - 5*i}–${55 - 5*i} min ago · ${number(buckets[i],0)} tokens`;
    bar.setAttribute('aria-label',label);
    bar.dataset.tip = label;
    bar.firstChild.style.height = ((buckets[i] || 0) / peak * 100) + '%';
  });
  $('#uptime').textContent = on && server.on_s != null ? 'Up ' + duration(server.on_s)
    + (server.active_pct == null ? '' : ' · ' + number(server.active_pct,0) + '% active') : '';
  $('#uptime').title = server.observed_pct != null && server.observed_pct < 95 ? 'Activity since monitoring started' : '';
  const vram = mib => mib == null ? '—' : number(mib / 1024);
  const used = gpu?.vram_used_mib ?? s.system.gpu.vram_used_mib;
  const total = gpu?.vram_total_mib ?? s.system.gpu.vram_total_mib;
  $('#gpu-name').textContent = s.system.gpu.name?.replace(/^(AMD )?Radeon /, '') || 'Graphics';
  $('#temperature').textContent = gpu?.temp_c == null ? '' : number(gpu.temp_c,0) + ' °C';
  const known = used != null && total > 0;
  $('#memory').textContent = known ? vram(used) + ' / ' + vram(total) + ' GiB' : 'Unavailable';
  $('#vram-fill').style.width = (known ? Math.min(100, Math.max(0, used / total * 100)) : 0) + '%';
  $('#free').textContent = known ? vram(Math.max(0, total - used)) + ' GiB free' : '';
  const target = [s.last, s.system.recommendation?.profile_id, ...s.models.map(m => m.id)]
    .map(id => s.models.find(m => m.id === id && m.downloaded && m.fit !== 'none')).find(Boolean);
  const start = !s.system.blockers?.length ? target : null;
  const quick = failing ? mutate('restart','Restart',s.active.id,'mini') : on ? mutate('stop','Stop','','mini')
    : ['starting','stopping'].includes(s.active?.state) ? '<button class="mini" disabled>Wait…</button>'
    : start ? mutate('start','Start',start.id,'mini') : '';
  if (!on && start && s.active?.state === 'stopped') {
    $('#model-name').textContent = modelName(start);
    $('#model-name').title = 'Stopped';
  }
  $('#phase').parentElement.hidden = !on;
  update('#quick', quick);
}

const phases = {checking:'Checking requirements', pulling_image:'Downloading runtime', downloading_model:'Downloading model',
  checking_weights:'Checking downloaded file',
  downloading:'Downloading', installing:'Installing', starting:'Starting', loading_model:'Loading model', configuring:'Configuring', verifying:'Checking connection'};
const states = {queued:'Queued', failed:'Failed', needs_action:'Needs attention', cancelled:'Cancelled'};
export const finished = job => ['succeeded','failed','cancelled'].includes(job.state);
export function jobs(s) {
  for (const job of s.jobs.values()) {
    let row = document.getElementById('job-' + job.id);
    if (job.state === 'succeeded' || job.hidden) {
      row?.remove();
      continue;
    }
    const ended = finished(job);
    const stage = states[job.state] || phases[job.phase] || 'Working';
    const app = s.apps.find(a => a.id === job.target);
    const target = app ? appName(app) : modelName(s.models.find(m => m.id === job.target)) || job.target;
    const title = [stage,target].filter(Boolean).join(' · ');
    if (!row) {
      row = document.createElement('section');
      row.className = 'job';
      row.id = 'job-' + job.id;
      $('#jobs').append(row);
    }
    if (row.dataset.title !== title) {
      row.dataset.title = title;
      $('#announcement').textContent = title;
      row.innerHTML = `${ended ? '' : '<progress aria-label="' + esc(stage) + '"></progress>'}
        <div class="line"><strong>${esc(title)}</strong><span class="message"></span>
        <div class="actions">${button('logs','Logs',job.id,'quiet mini')}
        ${ended ? button('dismiss','Dismiss',job.id,'mini') : mutate('cancel','Cancel',job.id,'mini')}</div></div>`;
    }
    const progress = row.querySelector('progress');
    const details = [];
    if (progress && job.total_bytes > 0 && job.done_bytes != null) {
      progress.max = job.total_bytes;
      progress.value = job.done_bytes;
      details.push(number(job.done_bytes / 1e9,2) + '/' + number(job.total_bytes / 1e9,2) + ' GB');
      if (job.bytes_per_s != null) details.push(number(job.bytes_per_s / 1e6) + ' MB/s');
      if (job.eta_s != null) details.push(duration(job.eta_s) + ' left');
    } else progress?.removeAttribute('value');
    const message = job.error?.message || job.message;
    row.querySelector('.message').textContent = details.join(' · ') || (message === stage ? '' : message || '');
  }
}
