import { baseURL } from '../api.js';
import { esc, plain, button, mutate, icon, badge, dot, commandBlock } from '../elements.js';

const names = {'open-webui':'Open WebUI', executor:'Executor.sh', searxng:'SearXNG', hermes:'Hermes', openclaw:'OpenClaw'};
const roles = {
  'open-webui':'Local chat UI', executor:'Local MCP tool gateway', searxng:'Private meta-search',
  hermes:'Autonomous CLI agent', openclaw:'Multi-channel agent'
};
export const appName = app => names[app.id] || app.name;
const providers = {off:'Off', duckduckgo:'DuckDuckGo', searxng:'SearXNG'};
const access = {off:'Local', tailscale:'Tailscale', lan:'LAN'};

export function defaults(app) {
  if (app.id === 'open-webui') return {
    search: app.wired?.search || 'off', executor: !!app.wired?.executor,
    ...(app.owned === false ? {} : {share: app.share || 'off'})
  };
  if (['hermes', 'openclaw'].includes(app.id)) return {
    mode: app.wired?.mode || (app.owned ? '' : 'add'), executor: !!app.wired?.executor,
    search: app.wired?.search === 'searxng' ? 'searxng' : 'unchanged'
  };
  return {};
}

function choice(label, key, options, value) {
  return `<div class="line setting"><span>${label}</span><div role="group" aria-label="${label}" class="segments">
    ${Object.entries(options).map(([id,text]) => `<label>
      <input type="radio" name="${key}" value="${id}" ${value === id ? 'checked' : ''}>
      <span>${text}</span></label>`).join('')}</div></div>`;
}
function configuration(app, s) {
  const saved = defaults(app);
  const draft = s.drafts.get(app.id) || saved;
  const changed = Object.keys(draft).some(key => draft[key] !== saved[key]);
  const modes = {add:'Add', default:'Default'};
  const web = app.id === 'open-webui';
  const search = draft.search === 'searxng' || draft.search === 'duckduckgo';
  const local = s.apps.find(a => a.id === 'searxng');
  const install = draft.search === 'searxng' && !local?.owned && !local?.connected;
  return `<form class="settings"><fieldset data-write disabled data-config="${esc(app.id)}">
    <legend class="sr">${esc(appName(app))} settings</legend>
    ${web ? choice('Web Search', 'search', providers, draft.search) + (app.owned === false ? '' : choice('Access', 'share', access, draft.share))
      : choice('Mode', 'mode', saved.mode === '' ? {'':'Auto', ...modes} : modes, draft.mode)
        + choice('Web Search', 'search', {unchanged:'Keep current', searxng:'SearXNG'}, draft.search)}
    <label class="line setting">Executor MCP<input type="checkbox" role="switch" name="executor" ${draft.executor ? 'checked' : ''}></label>
    ${search ? `<small>${install ? 'Installs a local SearXNG copy. ' : ''}Search engines receive your queries.</small>` : ''}
    ${web && draft.share && draft.share !== 'off' ? '<small>Other devices can reach sign-in. Keep authentication enabled.</small>' : ''}
    <div class="actions end">
      ${app.actions.includes('undo') ? mutate('app-undo','Undo',app.id,'quiet') : ''}
      ${changed ? button('discard','Discard',app.id,'quiet') : ''}
      ${mutate('configure', 'Review & Apply', app.id, 'primary')}
    </div>
  </fieldset></form>`;
}

const fields = {
  url: ['Address', 'type="url" required pattern="https?://.+" title="An address that starts with http:// or https://" autocomplete="off" spellcheck="false"'],
  api_key: ['API key', 'type="password" autocomplete="off"'],
  email: ['Email', 'type="email" autocomplete="username"'],
  password: ['Password', 'type="password" autocomplete="current-password"']
};
const connections = {
  'open-webui': {port:3000, fields:['url','api_key','email','password'],
    note:'Use an administrator’s API key, or their email and password. Your chats, providers and settings stay as they are.'},
  executor: {port:4312, fields:['url','api_key'], note:'The API key is optional if this Executor doesn’t ask for one.'},
  searxng: {port:8080, fields:['url'], note:'JSON must be on in its search formats. Connecting sends no search.'}
};
export const connecting = app => ({url: app.url || '', ...Object.fromEntries((connections[app.id]?.fields || []).slice(1).map(key => [key, '']))});
function connection(app, s) {
  const form = connections[app.id];
  const draft = s.connecting.get(app.id) || connecting(app);
  return `<form class="settings" data-connect="${esc(app.id)}"><fieldset data-write disabled data-connect="${esc(app.id)}">
    <legend class="sr">Connect your own ${esc(appName(app))}</legend>
    ${form.fields.map(key => `<label class="line setting">${fields[key][0]}
      <input class="field" name="${key}" value="${esc(draft[key])}" ${fields[key][1]}
        ${key === 'url' ? `placeholder="http://127.0.0.1:${form.port}"` : ''}></label>`).join('')}
    <small>${form.note}</small>
    <div class="actions end">
      <button type="submit" class="primary" data-action="connect" data-id="${esc(app.id)}">Connect</button>
    </div>
  </fieldset></form>`;
}

function credentials(value) {
  if (!value?.password) return '';
  return `<section class="credentials line" aria-label="Open WebUI sign-in">
    <div><strong>Open WebUI sign-in</strong><small>Save before dismissing</small></div>
    <div><code>${esc(value.email)}</code><code>${esc(value.password)}</code></div>
    <div class="actions"><button data-action="password" aria-label="Copy password">Copy</button>
    ${mutate('saved', 'Dismiss', 'open-webui', 'quiet')}</div>
  </section>`;
}
function appStatus({id, state, wired, connected}) {
  // A saved model link survives a container stop. Only CLI agents use it as their status.
  if (state === 'error') return {tone:'bad', label:'Error'};
  if (state === 'needs_action') return {tone:'warn', label:'Needs attention'};
  if (state === 'running') return {tone:'ok', label:connected ? 'Connected' : 'Running'};
  if ((state === 'installed' || state === 'external') && wired?.model && (id === 'hermes' || id === 'openclaw')) {
    return {tone:'ok', label:wired.mode === 'default' ? 'Default' : 'Linked'};
  }
  return {tone:'', label:state === 'external' ? 'Detected' : plain(state).replace(/^./, c => c.toUpperCase())};
}
function tags(app, status) {
  const {wired = {}, state, id} = app;
  const labels = state === 'running' && !app.connected ? [] : [status.label];
  if (id === 'open-webui' && (app.owned || app.connected)) {
    const searchLabel = wired.search === 'other' ? 'Custom' : wired.search === 'unknown' ? 'Unknown' : (providers[wired.search] || 'Off');
    labels.push('Search: ' + searchLabel);
    if (app.owned) labels.push(access[app.share] === 'Local' ? 'Local only' : access[app.share]);
  }
  if (wired.executor) labels.push('Uses Executor MCP');
  if (!labels.length) labels.push(status.label);
  return labels.map(badge).join('');
}
function appRow(app, s) {
  const { id, actions = [], notice, commands = [], state } = app;
  const separate = state === 'external' && actions.includes('install');
  const labels = {install: separate ? 'Install copy' : 'Install', start:'Start', stop:'Stop'};
  const config = actions.includes('configure');
  const connect = actions.includes('connect') && !!connections[id];
  const drawer = config || connect;
  const expanded = s.expanded === id;
  const controls = actions.map(a => {
    if (a === 'open' && app.url) return button('open', 'Open', id, id === 'open-webui' ? 'primary' : '');
    if (Object.hasOwn(labels,a)) return mutate('app-' + a, labels[a], id);
    if (a === 'disconnect') return mutate('app-disconnect', 'Disconnect', id, 'quiet');
    if (a === 'configure' || (a === 'connect' && connect)) return `<button data-action="expand" data-id="${esc(id)}" aria-controls="config-${esc(id)}"
      aria-expanded="${expanded}">${a === 'connect' ? (state === 'external' ? 'Use existing' : 'Connect') : 'Configure'} ${icon('chevron')}</button>`;
    if (a === 'undo' && !config) return mutate('app-undo','Undo',id);
    return '';
  }).join('');
  const status = appStatus(app);
  const message = typeof notice === 'string' ? notice : notice?.message;
  return `<section class="app" aria-labelledby="app-${esc(id)}">
    <div class="app-row row">
      <div class="identity">${dot(status.tone, status.label)}<strong id="app-${esc(id)}">${esc(appName(app))}</strong></div>
      <span class="role">${esc(roles[id])}</span>
      <div class="tags">${tags(app, status)}</div>
      <div class="actions">${controls}</div>
    </div>
    ${drawer ? `<div id="config-${esc(id)}" class="expander" ${expanded ? '' : 'inert'}>
      <div>${config ? configuration(app, s) : connection(app, s)}</div></div>` : ''}
    ${message ? `<p class="hint">${esc(message)}</p>` : ''}
    ${commandBlock(notice?.action)}
    ${commands.map(commandBlock).join('')}
    ${app.share && app.share !== 'off' && app.url ? commandBlock({label:'Share URL',command:app.share_url || app.url}) : ''}
  </section>`;
}
export function apps(s) {
  return `${credentials(s.credentials)}
    ${s.apps.map(app => appRow(app, s)).join('') || '<p>' + esc(s.appNotice || 'No apps available.') + '</p>'}
    <details class="coding"><summary>${icon('chevron')}Coding tools</summary>
      ${commandBlock({label:'Base URL', command:baseURL})}
      ${commandBlock({label:'Model', command:'exl3-local'})}
      <dl>
        <dt>Claude Code</dt><dd>Requires an Anthropic-compatible gateway.</dd>
        <dt>OpenCode</dt><dd>Add an OpenAI-compatible provider.</dd>
        <dt>Codex CLI</dt><dd>Use a custom provider with a Responses adapter if required.</dd>
        <dt>T3 Code</dt><dd>Select the local provider and model in your thread.</dd>
      </dl>
    </details>`;
}
export function preview(data, id) {
  const display = value => esc(value == null ? 'Unset' : typeof value === 'object' ? JSON.stringify(value) : value);
  const backup = data.backup ? 'Settings will be backed up before applying.'
    : id === 'open-webui' ? 'Open WebUI stores these settings in its database. No backup or undo is available.'
    : 'No backup is available for this change.';
  return (data.changes || []).map(c => `<div class="diff"><small>${esc(c.target)}</small> <strong>${esc(c.key)}</strong>
    <div><span class="sr">Before</span><code>${display(c.from)}</code> → <span class="sr">After</span><code>${display(c.to)}</code></div></div>`).join('') +
    `<p>${data.backup ? '' : dot('warn','Warning')} ${backup}</p>`;
}
