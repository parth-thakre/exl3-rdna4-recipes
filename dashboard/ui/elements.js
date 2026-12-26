export const $ = selector => document.querySelector(selector);
export const esc = value => String(value ?? '').replace(/[&<>"']/g, c => ({
  '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'
})[c]);
export const plain = value => String(value || '').replaceAll('_', ' ');
export const number = (value, digits = 1) => value == null ? '—' :
  Number(value).toLocaleString('en-US', { maximumFractionDigits: digits });
export const gb = value => number(value) + ' GB';
export const duration = s => s == null ? '—' : s >= 3600
  ? Math.floor(s / 3600) + 'h ' + Math.floor(s % 3600 / 60) + 'm'
  : s >= 60 ? Math.floor(s / 60) + 'm ' + Math.floor(s % 60) + 's' : Math.floor(s) + 's';

const paths = {
  bolt: 'M14 2 4 14h7l-1 8 10-12h-7z',
  qwen: 'M12 2 7 10H3l5 9h4l2 3 5-9-2-3h4l-5-8h-4ZM7 10l5 9m5-9H7m5 9 5-9-5-8',
  glimmer: 'M10 3q0 10 9 10-9 0-9 9 0-9-9-9 9 0 9-10ZM19 2v6m-3-3h6',
  inkling: 'M12 2C9 7 4 11 4 15a8 8 0 0 0 16 0c0-4-5-8-8-13ZM8 14q0 4 4 4',
  nemo: 'M3 5 9 8a11 11 0 0 1 6 0l6-3v10c0 8-18 8-18 0zM8 12v2m8-2v2m-5 2h2',
  activity: 'M3 19V5m0 14h18M6 14l4-5 4 3 6-8',
  bars: 'M4 20V10h4v10H4zm6 0V4h4v16h-4zm6 0V7h4v13h-4z',
  panel: 'M4 4h16q2 0 2 2v12q0 2-2 2H4q-2 0-2-2V6q0-2 2-2ZM15 4v16',
  copy: 'M9 8h10q2 0 2 2v10q0 2-2 2H9q-2 0-2-2V10q0-2 2-2ZM4 16q-2 0-2-2V4q0-2 2-2h10q2 0 2 2v1',
  gpu: 'M2 5h20v13H2zM6 18v2h10v-2M12 11.5a3.5 3.5 0 1 1-7 0 3.5 3.5 0 1 1 7 0ZM16 9h3m-3 5h3',
  chip: 'M7 4h10q3 0 3 3v10q0 3-3 3H7q-3 0-3-3V7q0-3 3-3ZM9 9h6v6H9zM8 1v3m8-3v3M8 20v3m8-3v3M1 8h3m-3 8h3m16-8h3m-3 8h3',
  models: 'm12 2 10 5-10 5L2 7zM2 12l10 5 10-5M2 17l10 5 10-5',
  apps: 'M3 3h7v7H3zM14 3h7v7h-7zM3 14h7v7H3zM14 14h7v7h-7z',
  health: 'M2 12h5l3-9 4 18 3-9h5',
  external: 'M5 19 19 5M6 5h13v13',
  screen: 'M4 4h16q2 0 2 2v10q0 2-2 2H4q-2 0-2-2V6q0-2 2-2ZM12 18v3m-4 0h8',
  moon: 'M21 14a9.5 9.5 0 0 1-11-11 9.5 9.5 0 1 0 11 11Z',
  sun: 'M17 12a5 5 0 1 1-10 0 5 5 0 0 1 10 0ZM12 1v2m0 18v2M1 12h2m18 0h2M4 4l1.5 1.5m13 13L20 20M4 20l1.5-1.5m13-13L20 4',
  menu: 'M3 5h18M3 12h18M3 19h18',
  close: 'M5 5l14 14M5 19 19 5',
  check: 'm4 12 5 5L20 6',
  folder: 'M2 7V5q0-2 2-2h5l3 3h8q2 0 2 2v10q0 2-2 2H4q-2 0-2-2V7ZM2 9h20',
  terminal: 'm4 6 6 6-6 6m9 0h7',
  chat: 'M21 11a9 9 0 0 1-13 8l-5 2 1-6a9 9 0 1 1 17-4Z',
  search: 'M17 10a7 7 0 1 1-14 0 7 7 0 0 1 14 0Zm-2 5 6 6',
  download: 'M12 2v13m-5-5 5 5 5-5M4 15v4q0 2 2 2h12q2 0 2-2v-4',
  chevron: 'm9 5 7 7-7 7'
};
export const icon = name => `<svg aria-hidden="true" viewBox="0 0 24 24" width="15" height="15" fill="none"
  stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round"><path d="${paths[name]}"/></svg>`;
export const dot = (tone, label) => `<span class="dot ${tone}" title="${esc(label)}"><span class="sr">${esc(label)}</span></span>`;
export const badge = text => text ? `<span class="badge">${esc(text)}</span>` : '';

export function button(action, label, id = '', style = '', write = false) {
  const glyph = action === 'open' ? icon('external') : action === 'download' ? icon('download') : '';
  return `<button type="button" data-action="${action}" data-id="${esc(id)}" class="${style}" ${write ? 'data-write disabled' : ''}>${esc(label)}${glyph}</button>`;
}
export const mutate = (action, label, id, style) => button(action, label, id, style, true);
export function commandBlock(action) {
  if (!action) return '';
  const { label, command } = action;
  if (!command) return label ? '<p>' + esc(label) + '</p>' : '';
  return `<div class="command"><span>${esc(label || 'Terminal')}</span>
    <code tabindex="0">${esc(command)}</code>
    <button type="button" class="quiet" data-action="copy-command" data-id="${esc(command)}"
      aria-label="Copy ${esc(label || 'command')}">Copy</button></div>`;
}

export function dialog(title, content, accept, cancel = 'Cancel') {
  const el = $('#modal');
  el.innerHTML = `<h2 id="dialog-title">${esc(title)}</h2>${content}
    <form method="dialog" class="actions end">
      <button value="cancel" autofocus>${esc(accept ? cancel : 'Close')}</button>
      ${accept ? `<button class="primary" value="yes">${esc(accept)}</button>` : ''}
    </form>`;
  el.returnValue = '';
  el.showModal();
  return new Promise(resolve => {
    el.addEventListener('close', () => {
      const accepted = el.returnValue === 'yes';
      el.replaceChildren();
      resolve(accepted);
    }, { once: true });
  });
}

let timer;
export function feedback(message) {
  $('#feedback').textContent = message;
  clearTimeout(timer);
  timer = setTimeout(() => { $('#feedback').textContent = ''; }, 3000);
}
