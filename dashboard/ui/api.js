// Browser boundary. A native shell can replace the transport and system actions here.
const sessionKey = 'exl3:session';
let token;
let launch = 0;
try { localStorage.removeItem('exl3:token'); } catch { /* Remove the old persistent key when possible. */ }
try { token = sessionStorage.getItem(sessionKey); } catch { /* Read only until launched. */ }

export async function consumeLaunchKey() {
  const fragment = location.hash.slice(1).split(/[&#?]/);
  const params = new URLSearchParams(fragment.join('&'));
  if (!params.has('c') && !params.has('k')) return false;
  const route = fragment.find(part => ['models','activity','benchmarks','apps','settings','setup','picker','troubleshoot','live'].includes(part));
  history.replaceState(history.state, '', location.pathname + location.search + (route ? '#' + route : ''));

  const current = ++launch;
  token = null;
  try { sessionStorage.removeItem(sessionKey); } catch { /* Storage may be disabled. */ }
  const next = params.has('c') ? (await post('system/redeem', {code:params.get('c')})).token : params.get('k');
  if (current !== launch) return false;
  if (!next || typeof next !== 'string') throw new Error('Launch RDNA4 Lab again to make changes.');
  token = next;
  try { sessionStorage.setItem(sessionKey, token); } catch { /* Keep the token in memory. */ }
  return true;
}

export const demo = new URLSearchParams(location.search).get('demo') === '1';
export const standalone = !demo && document.documentElement.dataset.runtime === 'standalone';
export const baseURL = (demo ? 'http://127.0.0.1:8097' : location.origin) + '/v1';
const mock = demo ? await import('./demo.js') : null;

async function request(path, body) {
  if (mock) return mock.request(path, body);
  const headers = {};
  if (token) headers['X-EXL3-Token'] = token;
  if (body) headers['Content-Type'] = 'application/json';
  const response = await fetch('/api/' + path, {
    method: body ? 'POST' : 'GET', headers, body: JSON.stringify(body),
    cache: 'no-store', redirect: 'error', signal: AbortSignal.timeout(path.startsWith('diagnostics/') ? 120000 : 60000)
  });
  const raw = await response.text();
  let data;
  try { data = JSON.parse(raw); } catch { data = raw; }
  if (!response.ok) {
    const error = data?.error || {};
    throw Object.assign(new Error(error.message || 'The controller returned HTTP ' + response.status + '.'),
      error, { status: response.status });
  }
  return data;
}

export const get = path => request(path);
export const post = (path, body = {}) => request(path, body);
export const folders = path => get('system/folders?path=' + encodeURIComponent(path));
export function subscribe(path, handlers) {
  if (mock) return mock.subscribe(path, handlers);
  const stream = new EventSource('/api/' + path);
  for (const [name, handler] of Object.entries(handlers)) {
    stream.addEventListener(name, event => {
      if (name === 'open' || name === 'error') return handler();
      let data;
      try { data = JSON.parse(event.data); } catch { data = event.data; }
      handler(data);
    });
  }
  return () => stream.close();
}
export function openApp(address) {
  const url = new URL(address, location.origin);
  if (!['http:', 'https:'].includes(url.protocol)) throw new Error('Invalid app address.');
  window.open(url.href, '_blank', 'noopener,noreferrer');
}
export const copy = value => navigator.clipboard.writeText(value);
export function preference(name, value) {
  try {
    if (value !== undefined) localStorage.setItem('exl3:' + name, value);
    return localStorage.getItem('exl3:' + name);
  } catch { return value; }
}
