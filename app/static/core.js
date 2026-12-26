'use strict';
const $ = (id) => document.getElementById(id),
  panel = $('modal'),
  body = $('body');
const voiceProtection = {
  natural: '自然表演',
  balanced: '均衡表演',
  identity: '声线优先',
  steady: '稳中加强',
  forward: '加强表演',
  open: '放开表演',
};
const directionLabel = (part) =>
  (part.performance?.emotion || '原声') +
  (part.performance ? ' · ' + (voiceProtection[part.protection || 'natural'] || '自然表演') : '') +
  (part.stress ? ' · 重音「' + part.stress + '」' : '') +
  (part.pause_ms && !part.segments ? ' · ' + part.pause_ms + ' ms' : '');
const shapes = {
  network: 'M8 5h8v6H8zM12 11v4m-7 3v-3h14v3M3 18h4v3H3zm14 0h4v3h-4z',
  device: 'M3 4h18v13H3zM8 21h8m-4-4v4',
  mic: 'M9 5a3 3 0 0 1 6 0v6a3 3 0 0 1-6 0zM5 10v1a7 7 0 0 0 14 0v-1M12 18v4M8 22h8',
  chip: 'M5 5h14v14H5zM9 9h6v6H9zM9 2v3m6-3v3M9 19v3m6-3v3M2 9h3m-3 6h3m14-6h3m-3 6h3',
  drive: 'M3 13h18v7H3zM3 13l3-9h12l3 9M6 16.5h.2M10 16.5h.2',
  external: 'M14 4h6v6m0-6L10 14M10 5H4v15h15v-6',
  music:
    'M9 18V5l12-3v13M9 9l12-3M9 18a3.5 3 0 1 1-7 0 3.5 3 0 1 1 7 0M21 15a3.5 3 0 1 1-7 0 3.5 3 0 1 1 7 0',
  video: 'M3 5h12v14H3zM15 10l6-4v12l-6-4z',
  sliders: 'M3 6h5m4 0h9M8 4h4v4H8zM3 13h11m4 0h3M14 11h4v4h-4zM3 20h3m4 0h11M6 18h4v4H6z',
  music:
    'M10 18V6l10-3v12M10 9l10-3M10 18a3.5 2.5 0 1 1-7 0 3.5 2.5 0 1 1 7 0M20 15a3.5 2.5 0 1 1-7 0 3.5 2.5 0 1 1 7 0',
  pack: 'M3 7 12 3 21 7 12 11z M3 7v10l9 4 9-4V7 M12 11v10 M7.5 5l9 4',
  timeline: 'M3 5h18M3 19h18M6 10v4m4-6v8m4-6v4m4-5v6',
  left: 'm15 6-6 6 6 6',
  save: 'M4 4h13l3 3v13H4zM8 4v6h8V4M8 20v-6h8v6',
  copy: 'M9 9h11v12H9zM15 5V3H4v12h2',
  pin: 'M3 12h18M12 3v18',
  clock: 'M22 12a10 10 0 1 1-20 0 10 10 0 0 1 20 0M12 6v6l4 3',
  box: 'M3 7h6l2-3h5l2 3h3v13H3z M3 11h18',
  down: 'm6 9 6 6 6-6',
  right: 'm9 6 6 6-6 6',
  history: 'M3 12a9 9 0 1 0 3-6.7L3 8 M3 3v5h5 M12 7v5l3 2',
  help: 'M22 12a10 10 0 1 1-20 0 10 10 0 0 1 20 0 M9 9a3 3 0 1 1 4.5 2.6Q12 12.4 12 14 M12 17h.01',
  magic: 'M9 3q1 8 8 9-7 1-8 9-1-8-7-9 6-1 7-9 M18 2v6m-3-3h6m-2 11v5m-2.5-2.5h5',
  languages: 'M3 6h12M9 3v3m3 0q-2 8-9 11m3-8q1 4 6 7m1 5 4.5-11L22 21m-7.5-3h6',
  dice: 'M4 3h16q1 0 1 1v16q0 1-1 1H4q-1 0-1-1V4q0-1 1-1 M7.5 7.5h.2M12 12h.2M16.5 16.5h.2M16.5 7.5h.2M7.5 16.5h.2',
  plus: 'M12 5v14M5 12h14',
  wave: 'M2 10v4m5-8v12M12 2v20m5-15v10m5-7v4',
  layers: 'm2 7 10-5 10 5-10 5z M2 12l10 5 10-5M2 17l10 5 10-5',
  play: 'M6.5 4v16l13-8z',
  pause: 'M6 5h4v14H6z M14 5h4v14h-4z',
  edit: 'm4 15 12-12q1-1 2 0l3 3q1 1 0 2L9 20l-6 1zM14 5l5 5',
  heart: 'M20.5 5.8a5.5 5.5 0 0 0-8 0L12 6.4l-.6-.6a5.5 5.5 0 0 0-8 7.6L12 21l8.5-7.6a5.5 5.5 0 0 0 0-7.6Z',
  reuse: 'M4 10a8.5 8.5 0 1 1 1 7M4 4v6h6M10 14l2 2 4-5',
  export: 'M12 3v12m-5-5 5 5 5-5M4 15v5h16v-5',
  import: 'M12 15V3M7 8l5-5 5 5M4 15v5h16v-5',
  rewind: 'M5 5v14M19 5 8 12l11 7z',
  loop: 'M3 12V9q0-3 3-3h14l-3-3m3 3-3 3m4 3v3q0 3-3 3H4l3 3m-3-3 3-3',
  cut: 'M9 7a3.5 3.5 0 1 1-7 0 3.5 3.5 0 0 1 7 0M9 17a3.5 3.5 0 1 1-7 0 3.5 3.5 0 0 1 7 0M8 9l13 12M8 15 21 3',
  reset: 'M3 11a9 9 0 1 1 1.5 6M3 5v6h6',
  volume: 'M3 9h4l5-5v16l-5-5H3zM16 9q3 3 0 6m3-9q6 6 0 12',
  library: 'M4 4v16M8 4v16M13 6v14m3-16 5 15',
  search: 'M18 10.5a7.5 7.5 0 1 1-15 0 7.5 7.5 0 1 1 15 0M16 16l5 5',
  compare: 'M2 5h8v14H2zM14 5h8v14h-8z',
  sort: 'M3 6h12M3 12h8M3 18h5M18 5v14l-3-3m3 3 3-3',
  close: 'M5 5l14 14M5 19 19 5',
  more: 'M4 12h.1M12 12h.1M20 12h.1',
  folder: 'M3 5h7l2 2h9v12H3zM3 10h18',
  sword: 'M7 14 18 3h3v3L10 17M4 12l8 8M3 21l5-5',
  fire: 'M12 3q8 6 8 11a8 8 0 0 1-16 0q0-3 3-6l2 3q3-3 3-8ZM12 14q5 5 0 8-5-3 0-8',
  rain: 'M6 15a5 5 0 0 1 1-10 6 6 0 0 1 11 2 4 4 0 0 1 0 8M9 13l-1 4m5-4-2 8m6-8-2 6',
  check: 'M4 12l5 5L20 6',
  star: 'm12 2 3 7 7 1-5 5 1 7-6-4-6 4 1-7-5-5 7-1Z',
  info: 'M12 12v5m0-10h.1M22 12a10 10 0 1 1-20 0 10 10 0 1 1 20 0',
  wind: 'M3 8h11a3 3 0 1 0-3-3M3 12h16a3 3 0 1 0-1-6M3 16h11a3 3 0 1 1-3 3',
};
const icon = (name) =>
  '<svg class="glyph-' +
  name +
  '" viewBox="0 0 24 24" aria-hidden="true"><path ' +
  (['more', 'dice'].includes(name) ? 'style="stroke-width:3" ' : '') +
  'd="' +
  shapes[name] +
  '"/></svg>';
document.querySelectorAll('[data-i]').forEach((i) => (i.outerHTML = icon(i.dataset.i)));
document.querySelectorAll('button[title]').forEach((b) => b.setAttribute('aria-label', b.title));
const esc = (s) =>
  String(s ?? '').replace(
    /[&<>"']/g,
    (m) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[m]
  );
const clamp = (v, a, b) => Math.max(a, Math.min(v, b));
const when = (s) =>
  new Date(s).toLocaleString('zh-CN', {
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
    hour12: false,
  });
const common = '通用素材',
  all = '*',
  proj = (p) => p || common;
const kinds = {
  source: '生成原声',
  music: '背景音乐',
  voice: '角色配音',
  narration: '语音旁白',
  game: '游戏成品',
  take: '加工候选',
  baseline: '基准录音',
  import: '导入音频',
};
let timer,
  state = { items: [], jobs: [], projects: [], history: [] },
  scope = all,
  current,
  selected;
let favorites = false,
  reverse = false,
  ab = null,
  count = 2,
  desiredJob,
  follows = true;
let mode = 'library',
  tab = 'source',
  offset = 0,
  total = 0,
  pageSize = 50;
let returning = [],
  choosing = 0,
  searching = 0,
  refreshing = 0;
const storageKey = (key) => 'sb:' + state.workspace + ':' + key;
const draftKey = (it) => storageKey('edit:' + it.id + ':' + it.view_project);
const currentRef = (it) => it && { id: it.id, view_project: it.view_project, title: it.title };
const safe =
  (fn) =>
  async (...args) => {
    try {
      return await fn(...args);
    } catch (e) {
      report(e);
    }
  };
const selectedProject = (it) => it.view_project ?? it.project;
function option(value, label) {
  return '<option value="' + esc(value) + '">' + esc(label) + '</option>';
}
function toast(message, err = false) {
  if (panel.open) {
    let msg = $('message');
    if (msg) {
      msg.textContent = message;
      msg.className = err ? 'error' : 'hint';
      msg.scrollIntoView({ block: 'nearest' });
      return;
    }
  }
  $('toast').textContent = message;
  $('toast').hidden = false;
  clearTimeout(timer);
  timer = setTimeout(() => ($('toast').hidden = true), err ? 6500 : 3200);
}
const report = (e) => toast(e.message || String(e), true);
async function api(key, data, raw = false) {
  const opt =
    data == null
      ? {}
      : {
          method: 'POST',
          headers: {
            'Content-Type':
              data instanceof Blob
                ? data.type === 'application/octet-stream'
                  ? 'application/octet-stream'
                  : 'audio/wav'
                : 'application/json',
            'X-SoundBench': '1',
          },
          body: data instanceof Blob ? data : JSON.stringify(data),
        };
  opt.headers = opt.headers || {};
  if (state.instance) opt.headers['X-SoundBench-Instance'] = state.instance;
  const r = await fetch('/api/' + key, opt);
  if (!r.ok) throw Error((await r.json()).error || '操作失败');
  return raw ? r.blob() : r.json();
}
function click(id, fn) {
  $(id).onclick = async (e) => {
    try {
      await fn(e);
    } catch (e) {
      report(e);
    }
  };
}
function modal(title, content) {
  $('modalTitle').textContent = title;
  body.innerHTML = content + '<div id="message" role="status"></div>';
  if (!panel.open) panel.showModal();
  panel.scrollTop = 0;
}
click('close', () => panel.close());
panel.onclick = (e) => {
  if (e.target === panel) {
    const b = panel.getBoundingClientRect();
    if (e.clientX < b.left || e.clientX > b.right || e.clientY < b.top || e.clientY > b.bottom) panel.close();
  }
};
const selectOptions = (sel, values = ['', ...state.projects]) =>
  values
    .map(
      (p) =>
        '<option value="' + esc(p) + '" ' + (p === sel ? 'selected' : '') + '>' + esc(proj(p)) + '</option>'
    )
    .join('');
