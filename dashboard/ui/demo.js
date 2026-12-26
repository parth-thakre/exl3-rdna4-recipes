// Loaded exclusively by ?demo=1. All changes live in memory until reload.
const system = {
  onboarding_complete: false,
  gpu: {found:true, supported:true, name:'Radeon RX 9070 XT', gfx:'gfx1201', vram_total_mib:16304, vram_free_mib:16247, held_mib:57},
  ram: {class_gb:32, total_gib:30.2}, cpu: {name:'Ryzen 7 9700X', simd:'avx512-vbmi'},
  storage: {models_dir:'/home/demo/Models', kind:'ssd', writable:true, free_gb:412},
  engine: {ready:true, selected:'Podman'}, blockers: [],
  recommendation: {profile_id:'nemochonk-256k', fit:'tight', reasons:['Flagship 95B quality on 32 GB RAM', 'Layer-streamed vision on by default']}
};
const default_mode = system.gpu.held_mib >= 200 ? 'desktop' : 'full_gpu';
function recipe(k, slots, fit, note, env = {CTX:k + 'k'}, speed = {}) {
  return {...speed, supported:fit !== 'none', context:k * 1024 - 256, slots, fit, note, env, fit_reason:fit === 'good' ? null : note};
}
// Demo metadata mirrors the catalog without requiring a running server.
const specs = {
  'qwen4-radiance-iq4r-256k': ['qwen4-35b-a3b', 32, 24, 24, null, 128],
  'qwen4-radiance-iq3r-256k': ['qwen4-35b-a3b', 32, 24, 24, null, 128],
  'glimmer-radiance-256k': ['glimmer-coder393', 32, 10, 10, null, 128],
  'breadchonk-radiance-256k': ['breadchonk-95b', 32, 24, 24, null, 128],
  'glimmer-radiance-wave3-512k': ['glimmer-coder393-wave3', 32, 10, 10, null, 128],
  'breadchonk-radiance-wave3-512k': ['breadchonk-95b-wave3', 32, 24, 24, null, 128],
  'qwen4-256k': ['Qwen4-35B-A3B-EXL3-3.65bpw', 32, 16, 16, 2200, 900],
  'qwen4-1m': ['Qwen4-35B-A3B-EXL3-3.65bpw', 32, 20, 20, null, 150],
  'glimmer-256k': ['Muse-Glimmer-1.5-30B-EXL3-3.0bpw', 16, 6, 6, 950, 100],
  'glimmer-128k': ['Muse-Glimmer-1.5-30B-EXL3-3.5bpw', 16, 6, 6, 950, 100],
  'qwen38-96k': ['Qwen3.8-27B-EXL3-SC3.0bpw-H4', 16, 6, 6, 2100, 1000],
  'inkling-128k': ['Inkling-2-Mini-EXL3-3.6bpw', 16, 6, 6, 1000, 100],
  'nemochonk-256k': ['NemoChonk-Nano-95B-A7B-EXL3-SC2.60bpw', 32, 27, 25.2, 1100, 100],
};
const models = [
  ['nemochonk-256k', 'NemoChonk 95B', 34.1, 97,
    recipe(256, 2, 'tight', '400 experts per layer in RAM to leave desktop headroom.', {SPLIT:'400', CHUNK:'8192'}, {speed_tps:null}),
    recipe(256, 2, 'tight', '368 experts per layer in RAM with 8,192-token chunks. Close other apps first.', {SPLIT:'368', CHUNK:'8192'})],
  ['glimmer-256k', 'Muse-Glimmer 1.5', 16.3, 128.2,
    recipe(128, 2, 'tight', 'Shorter context to leave room for the desktop.', undefined, {speed_tps:null}),
    recipe(256, 2, 'tight', 'Fills the card at full context.')],
  ['glimmer-128k', 'Muse-Glimmer 1.5 · 3.5bpw', 18.2, 126.8,
    recipe(64, 2, 'tight', 'Shorter context to leave room for higher precision weights.', undefined, {speed_tps:null}),
    recipe(128, 2, 'good', 'Full context with higher precision weights.')],
  ['qwen38-96k', 'Qwen3.8 27B', 14.3, 162.3,
    recipe(96, 3, 'good', 'Leaves room for a busy desktop.'),
    recipe(128, 3, 'good', 'Longer context on a free card.', {CTX:'128k'}, {speed_tps:155})],
  ['inkling-128k', 'Inkling 2 Mini', 13.3, 152.5,
    recipe(128, 1, 'tight', 'MTP drafting with one request at a time.', {BATCH:'1', DRAFT:'mtp'}, {speed_tps:null}),
    recipe(128, 3, 'good', 'DFlash2 drafting with up to three requests at once.', {BATCH:'3', DRAFT:'dflash2'})],
  ['qwen4-256k', 'Qwen4 35B', 39.6, 162,
    recipe(256, 4, 'good', '160 experts per layer in RAM to leave desktop headroom.', {SPLIT:'160'}, {speed_tps:117.4}),
    recipe(256, 4, 'good', '128 experts per layer in RAM on a free card.', {SPLIT:'128'})],
  ['qwen4-1m', 'Qwen4 35B · 1M', 39.6, 98.2,
    recipe(1024, 1, 'none', '1M context requires Full GPU and a free card.', {}),
    recipe(1024, 1, 'good', '1M context for a single request on a free card.', {CTX:'1m', SPLIT:'240'})],
  ...[
    ['qwen4-radiance-iq4r-256k', 'Qwen4 35B · Radiance IQ4R', 43.5, 204],
    ['qwen4-radiance-iq3r-256k', 'Qwen4 35B · Radiance IQ3R', 40.7, 225.8],
    ['glimmer-radiance-256k', 'Glimmer 1.5 · Radiance Coder393', 17.9, 150.9],
    ['breadchonk-radiance-256k', 'Breadchonk 95B · Radiance v3', 39.9, 100.0],
    ['glimmer-radiance-wave3-512k', 'Glimmer 1.5 · Radiance Wave 3', 17.9, 195.4, 512, 2],
    ['breadchonk-radiance-wave3-512k', 'Breadchonk 95B · Radiance Wave 3', 39.9, 96.6, 512, 1]
  ].map(([id, name, size, speed, k = 256, slots = 1]) => [
    id, name, size, speed,
    {...recipe(k, slots, 'none', 'Choose Full GPU for Radiance and close other GPU apps.', {}), context:k * 1024},
    {...recipe(k, slots, 'tight', k === 512 ? 'On-demand vision. Use a local NVMe SSD.' : 'Text only. Use a local NVMe SSD.', {}), context:k * 1024}, 'radiance'
  ])
].map(([id,name,download_gb,speed_tps,desktop,full_gpu,backend = "tabby"]) => {
  const [served_model, min_ram_gb, desktopRAM, fullRAM, desktopVRAM, fullVRAM] = specs[id];
  const draft = id.startsWith('nemochonk') || id.startsWith('breadchonk') ? 'mtp' : 'dflash2';
  const modes = {
    desktop:{speed_tps, free_ram_gib:desktopRAM, max_held_mib:desktopVRAM, draft:desktop.env.DRAFT || draft, ...desktop},
    full_gpu:{speed_tps, free_ram_gib:fullRAM, max_held_mib:fullVRAM, draft:full_gpu.env.DRAFT || draft, ...full_gpu}
  };
  return {id,name,backend,download_gb,served_model,min_ram_gb,vision:backend === 'radiance' ? id.includes('-wave3-') : id !== 'qwen4-1m',tools:true,downloaded:false,
    ...modes[default_mode], modes};
});
let active = {state:'stopped'};
const search = {id:'searxng', name:'SearXNG', state:'not_installed', owned:false, actions:['install','connect']};
const apps = [
  {id:'open-webui', name:'Open WebUI', state:'running', owned:true, share:'off',
    wired:{model:true, executor:false, search:'off'}, actions:['open','stop','configure'], url:'http://127.0.0.1:3080',
    credentials_once:{email:'demo@localhost.test', password:'demo-only-password'}},
  {id:'executor', name:'Executor.sh', state:'external', owned:false, actions:['open','connect'],
    notice:'You already have Executor. It won’t be changed.', url:'http://127.0.0.1:4312',
    commands:[{label:'Connect Claude Code', command:'claude mcp add --scope user executor -- /home/demo/.local/bin/executor mcp'}]},
  search,
  {id:'hermes', name:'Hermes Agent', state:'installed', owned:true, actions:['configure'],
    wired:{model:true, mode:'default', executor:false, search:'off'}},
  {id:'openclaw', name:'OpenClaw', state:'external', owned:false, actions:['configure'],
    wired:{model:true, mode:'add', executor:true, search:'off'}}
];
function runSearch() {
  Object.assign(search, {state:'running', owned:true, actions:['open','stop'], url:'http://127.0.0.1:8080', notice:null});
}
// What an app was like before the user connected their own.
const unlinked = new Map();
const tasks = [];
const report = {report_id:'demo',checks:[
  {title:'GPU and driver',status:'pass'}, {title:'Container engine',status:'pass'},
  {title:'Kernel logs',status:'skip',detail:'This account cannot read the kernel log.'}
]};
let tick = 0;
function usage() {
  const model = models.find(m => m.id === active.id);
  const state = !model ? 'off' : tick % 18 < 10 ? 'generating' : tick % 18 < 15 ? 'idle' : 'reading';
  const base = model?.modes[active.mode]?.speed_tps || 126;
  return {model,state, speed:{now_tps:base + 2.4 * Math.sin(Math.max(0, tick - 3)), last_tps:model ? base - 2 : null, prefill_pct:42},
    hour:!model && !tasks.some(t => t.kind === 'start_model' && t.state === 'succeeded')
      ? {tokens:0,requests:0,generated:0,read:0,buckets:Array(12).fill(0)}
      : {tokens:48210,requests:23,generated:31200,read:17010,buckets:[1100,2800,1200,5400,3300,1800,8100,6900,4210,7700,2100,3600]},
    server:{on_s:model ? 15120 + tick : 0, active_pct:model ? 18.4 : 0, observed_pct:100},
    gpu:{vram_used_mib:model ? 14790 : 57,vram_total_mib:16304,temp_c:model ? 71 : 41}};
}
const backups = new Map();
export async function request(path, body) {
  const [area,id,action] = path.split('?')[0].split('/');
  if (!body) {
    if (area === 'system' && id === 'folders') {
      const folder = new URLSearchParams(path.split("?")[1]).get("path") || "/";
      return {path:folder,parent:folder === '/' ? null : folder.slice(0,folder.lastIndexOf('/')) || '/', free_gb:412,kind:'ssd',writable:folder !== '/',
        entries:['Models','Downloads'].map(name => ({name,path:folder.replace(/\/$/,'') + '/' + name}))};
    }
    if (area === 'diagnostics') return 'EXL3 demo · GPU ready · Container engine ready · Kernel logs skipped';
    if (action === 'logs') return {lines:['Checking requirements','Running in demo mode']};
    return structuredClone({'system/auth':{writable:true}, 'system/detect':system, models:{active,models,default_mode}, apps:{apps},
      jobs:{jobs:tasks}, 'usage/bar':usage()}[path.split('?')[0]]);
  }
  if (area === 'system') {
    if (id === 'storage') system.storage.models_dir = body.models_dir;
    else system.onboarding_complete = true;
  }
  if (area === 'diagnostics') return report;
  if (area === 'jobs') tasks.find(t => t.id === id).state = 'cancelled';
  if (area === 'apps') {
    const app = apps.find(a => a.id === id);
    const web = id === 'open-webui';
    if (action === 'connect') {
      if (!/^https?:\/\/[^/@\s]+(\/[^?#\s]*)?$/.test(body.url || '')) {
        throw Object.assign(new Error('Enter the app’s address, such as http://127.0.0.1:3000'), {status:400,code:'bad_request'});
      }
      unlinked.set(id, structuredClone(app));
      delete app.commands;
      Object.assign(app, {state:'running', owned:false, connected:true, url:body.url.replace(/\/$/, ''), notice:null,
        actions:web ? ['open','configure','disconnect'] : ['open','disconnect']});
    } else if (action === 'disconnect') {
      for (const key of Object.keys(app)) delete app[key];
      Object.assign(app, unlinked.get(id));
    } else if (action === 'acknowledge') delete app.credentials_once;
    else if (action === 'configure') {
      const before = {...app.wired, share:app.share};
      const {confirm, share, ...settings} = body;
      if (settings.search === 'unchanged') delete settings.search;
      const after = {...settings, share};
      const changes = Object.keys(after).filter(key => before[key] !== after[key])
        .map(key => ({target:app.name,key,from:before[key],to:after[key]}));
      const startSearch = settings.search === 'searxng' && search.state !== 'running';
      if (startSearch) changes.unshift({target:'SearXNG',key:'Companion copy',from:search.owned ? 'Stopped' : 'Not installed',to:'Running'});
      if (web && app.notice && !changes.length) changes.push({target:app.name,key:'Connection',from:'Needs attention',to:'Check again'});
      if (path.includes('dry_run')) return {backup:!web, changes};
      if (share === 'lan' && app.share !== 'lan' && !confirm.includes('lan_http_warning')) {
        throw Object.assign(new Error('Anyone on your network can reach the sign-in page. HTTP is unencrypted, so others could read passwords and chats. You may need to open port 3080 in your firewall. Tailscale is safer.'),
          {status:409,code:'needs_confirm',confirm_code:'lan_http_warning',action:{label:'Share anyway'}});
      }
      if (startSearch) runSearch();
      if (web) {
        app.share = share;
        app.share_url = {lan:'http://192.168.1.20:3080', tailscale:'https://demo.example.test'}[share];
        app.state = 'running';
        app.notice = null;
      } else {
        backups.set(id, structuredClone(app.wired));
        app.actions = ['configure','undo'];
      }
      Object.assign(app.wired, settings);
    } else if (action === 'undo') {
      app.wired = backups.get(id);
      app.actions = ['configure'];
    } else if (id === 'searxng' && action !== 'stop') runSearch();
    else {
      app.state = action === 'stop' ? 'stopped' : 'running';
      app.actions = action === 'stop' ? ['start'] : web ? ['open','stop','configure'] : ['open','stop'];
    }
  }
  if (area === 'models') {
    if (id === 'stop') active = {state:'stopped'};
    else {
      const m = models.find(m => m.id === id);
      const confirmation = !m.downloaded ? 'large_download' : active.id ? 'replace_running' : null;
      if (action === 'start' && confirmation && !body.confirm.includes(confirmation)) {
        const current = models.find(item => item.id === active.id);
        throw Object.assign(new Error(m.downloaded ? current.name + ' will stop first.' : 'Download ' + m.download_gb + ' GB to ' + system.storage.models_dir + '?'),
          {status:409,code:'needs_confirm',confirm_code:confirmation});
      }
      const job_id = String(tasks.length + 1);
      tasks.push({id:job_id,target:id,kind:action + '_model',mode:body.mode,state:'queued'});
      return {job_id};
    }
  }
  return {};
}
export function subscribe(path, handlers) {
  if (path === 'stream') {
    const timer = setInterval(() => { tick++; handlers.bar(usage()); }, 1000);
    return () => clearInterval(timer);
  }
  const job = tasks.find(t => t.id === path.split('/')[1]);
  const m = models.find(item => item.id === job.target);
  let step = m.downloaded ? 9 : 0;
  const timer = setInterval(() => {
    if (job.state === 'cancelled') return handlers.done(job);
    job.state = 'running';
    job.phase = step < 2 ? 'pulling_image' : step < 9 ? 'downloading_model' : 'loading_model';
    job.total_bytes = job.phase === 'downloading_model' ? m.download_gb * 1e9 : null;
    job.done_bytes = job.total_bytes ? job.total_bytes * (step-2) / 6 : null;
    job.bytes_per_s = 85000000;
    job.eta_s = (job.total_bytes - job.done_bytes) / job.bytes_per_s;
    if (++step <= (job.kind === 'start_model' ? 11 : 9)) return handlers.progress({...job});
    job.state = 'succeeded';
    m.downloaded = true;
    const shared = [['qwen4-256k', 'qwen4-1m'], ['glimmer-radiance-256k', 'glimmer-radiance-wave3-512k'],
      ['breadchonk-radiance-256k', 'breadchonk-radiance-wave3-512k']].find(group => group.includes(m.id));
    if (shared) models.filter(item => shared.includes(item.id)).forEach(item => item.downloaded = true);
    if (job.kind === 'start_model') {
      active = {state:'ready',id:m.id,mode:job.mode,context:m.modes[job.mode].context,slots:m.modes[job.mode].slots};
      tick = 0;
    }
    handlers.done({...job});
  }, 600);
  return () => clearInterval(timer);
}
