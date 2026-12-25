'use strict';
let cursor = 0,
  cfg = {},
  drag,
  loop = false,
  nonce = 0,
  active = false,
  ctx,
  node,
  startTime,
  audition = null;
const clock = (t) => String(Math.floor(t / 60)).padStart(2, '0') + ':' + (t % 60).toFixed(3).padStart(6, '0');
const defaults = (it) => ({
  start: 0,
  end: it?.duration || 0,
  fade_in: 0,
  fade_out: 0,
  gain_db: 0,
  normalize: false,
});
function drawCanvas(c) {
  const box = c.getBoundingClientRect(),
    ratio = devicePixelRatio || 1;
  c.width = Math.round(box.width * ratio);
  c.height = Math.round(box.height * ratio);
  const g = c.getContext('2d');
  g.scale(ratio, ratio);
  return [g, box.width, box.height];
}
function draw() {
  if (!current) return;
  const [g, w, h] = drawCanvas($('wave')),
    len = current.duration;
  const x = 10,
    right = w - 10,
    width = w - 20,
    mid = (h + 19) / 2,
    H = (h - 42) / 2;
  const L = cfg.start / len,
    R = cfg.end / len;
  $('clip').style.left = x + L * width + 'px';
  $('clip').style.width = Math.max(1, (R - L) * width) + 'px';
  g.font = '10px Menlo, monospace';
  g.fillStyle = '#9499a3';
  g.strokeStyle = '#ffffff0d';
  g.lineWidth = 1;
  let labels = Math.max(3, Math.floor(width / 77));
  if (Math.abs(len - Math.round(len)) < 0.001 && len < 10)
    labels = Math.max(1, len * Math.max(1, Math.floor(labels / len)));
  for (let i = 0; i <= labels * 5; i++) {
    let X = Math.round(x + (i * width) / (labels * 5)) + 0.5;
    g.beginPath();
    g.moveTo(X, i % 5 ? 22 : 18);
    g.lineTo(X, i % 5 ? 26 : h - 6);
    g.stroke();
    if (!(i % 5)) {
      g.textAlign = i === 0 ? 'left' : i === labels * 5 ? 'right' : 'center';
      g.fillText(+((len * i) / labels / 5).toFixed(2) + 's', X, 14);
    }
  }
  g.fillStyle = '#ffffff0b';
  for (let p of [-0.5, 0, 0.5]) g.fillRect(x, mid + p * H, width, 1);
  const peaks = current.peaks,
    amp = Math.max(0.0001, ...current.peaks);
  const grad = g.createLinearGradient(0, mid - H, 0, mid + H);
  [
    [0, '#ffb475'],
    [0.43, '#ff9250'],
    [0.5, '#ffa365'],
    [0.56, '#ff8947'],
    [1, '#d55a2b'],
  ].forEach(([a, b]) => grad.addColorStop(a, b));
  const n = Math.floor(width / 2.8);
  for (let i = 0; i < n; i++) {
    let a = i / n,
      height = 0;
    for (let j = Math.floor(a * peaks.length); j < Math.ceil(((i + 1) / n) * peaks.length); j++)
      height = Math.max(height, peaks[j] || 0);
    let f = Math.min(
      cfg.fade_in ? ((len * a - cfg.start) * 1000) / cfg.fade_in : 1,
      cfg.fade_out ? ((cfg.end - a * len) * 1000) / cfg.fade_out : 1,
      1
    );
    if (a < L || a > R) f = 1;
    const ph = Math.max(0.8, Math.pow(clamp((height * f) / amp, 0, 1), 0.6) * H);
    g.fillStyle = a < L || a > R ? '#686d76' : grad;
    g.fillRect(x + (i * width) / n, mid - ph, Math.max(1, width / n - 0.82), 2 * ph);
  }
  for (let [a, b] of [
    [L, Math.min(R, L + cfg.fade_in / 1000 / len)],
    [R, Math.max(L, R - cfg.fade_out / 1000 / len)],
  ]) {
    if (a === b) continue;
    g.strokeStyle = '#ffdac1';
    g.beginPath();
    g.moveTo(x + width * a, mid);
    g.lineTo(x + width * b, mid - H);
    g.stroke();
  }
  progress();
}
function progress() {
  if (!current) return;
  if (active && node && ctx) {
    const t = ctx.currentTime - startTime;
    cursor = cfg.start + (loop ? t % (cfg.end - cfg.start) : Math.min(t, cfg.end - cfg.start));
  }
  $('cursor').style.left = 10 + (cursor / current.duration) * ($('waveBox').clientWidth - 20) + 'px';
  $('clock').textContent = clock(cursor);
}
function updateIcons() {
  $('play').innerHTML = icon(active ? 'pause' : 'play');
  document
    .querySelectorAll('.listen')
    .forEach((b) => (b.innerHTML = icon(active && b.dataset.id === selected ? 'pause' : 'play')));
}
function stopAudition() {
  if (audition) {
    audition.pause();
    audition = null;
  }
  document.querySelectorAll('[data-solo]').forEach((button) => (button.innerHTML = icon('play')));
}
function solo(button) {
  const same = audition?.dataset.asset === button.dataset.solo;
  stop();
  if (same) return;
  const audio = new Audio('/api/audio/' + button.dataset.solo);
  audition = audio;
  audio.dataset.asset = button.dataset.solo;
  const ended = () => {
    if (audio === audition) stopAudition();
  };
  audio.onended = ended;
  audio.onerror = () => {
    ended();
    report(Error('无法试听原料'));
  };
  button.innerHTML = icon('pause');
  audio.play().catch((e) => {
    if (audition === audio) {
      ended();
      report(e);
    }
  });
}
function stop() {
  stopAudition();
  if (node) {
    progress();
    node.onended = null;
    node.stop();
    node.disconnect();
    node = null;
  }
  active = false;
  nonce++;
  updateIcons();
}
function tick() {
  if (active) {
    progress();
    requestAnimationFrame(tick);
  }
}
async function play(fromStart = false) {
  if (!current) return;
  follows = false;
  stop();
  const token = nonce;
  active = true;
  updateIcons();
  if (fromStart || cursor >= cfg.end - 0.002 || cursor < cfg.start) cursor = cfg.start;
  try {
    ctx = ctx || new AudioContext();
    await ctx.resume();
    const blob = await api('preview', { id: selected, settings: cfg }, true);
    const buf = await ctx.decodeAudioData(await blob.arrayBuffer());
    if (nonce !== token) return;
    node = ctx.createBufferSource();
    node.buffer = buf;
    node.loop = loop;
    node.connect(ctx.destination);
    const offset = Math.min(buf.duration - 0.00001, Math.max(0, cursor - cfg.start));
    startTime = ctx.currentTime - offset;
    node.onended = () => {
      if (nonce !== token) return;
      node.disconnect();
      node = null;
      active = false;
      cursor = cfg.start;
      updateIcons();
      progress();
    };
    node.start(0, Math.max(0, offset));
    tick();
  } catch (e) {
    if (token === nonce) {
      stop();
      report(e);
    }
  }
}
function toggle() {
  return active ? stop() : play();
}
click('play', toggle);
click('rewind', () => {
  if (active) return play(true);
  cursor = cfg.start;
  progress();
});
click('loop', () => {
  loop = !loop;
  if (node) node.loop = loop;
  $('loop').classList.toggle('on', loop);
});
function sync(dirty = true) {
  $('start').value = cfg.start.toFixed(3);
  $('end').value = cfg.end.toFixed(3);
  $('fadeIn').value = cfg.fade_in;
  $('fadeOut').value = cfg.fade_out;
  $('norm').checked = cfg.normalize;
  $('gain').value = cfg.gain_db;
  range($('gain'));
  $('db').textContent = (cfg.gain_db > 0 ? '+' : '') + cfg.gain_db + ' dB';
  if (current) {
    if (dirty) localStorage.setItem(draftKey(current), JSON.stringify(cfg));
    $('saveEdit').classList.toggle('dirty', !!localStorage.getItem(draftKey(current)));
    cursor = clamp(cursor, cfg.start, cfg.end);
    draw();
  }
}
function moveTrim(side, t) {
  const min = Math.min(0.005, current.duration);
  if (side === 'start') cfg.start = clamp(t, 0, cfg.end - min);
  else cfg.end = clamp(t, cfg.start + min, current.duration);
  cursor = cfg.start;
  sync();
}
for (const id of ['start', 'end'])
  $(id).onchange = () => {
    stop();
    moveTrim(id, +$(id).value);
  };
for (const [el, name] of [
  ['fadeIn', 'fade_in'],
  ['fadeOut', 'fade_out'],
])
  $(el).onchange = () => {
    stop();
    cfg[name] = clamp(Math.round(+$(el).value), 0, 120000);
    sync();
  };
$('gain').oninput = () => {
  if (active) stop();
  cfg.gain_db = +$('gain').value;
  sync();
};
$('norm').onchange = () => {
  stop();
  cfg.normalize = $('norm').checked;
  sync();
};
click('reset', () => {
  stop();
  cfg = defaults(current);
  cursor = 0;
  sync();
});
function point(e) {
  const box = $('wave').getBoundingClientRect(),
    t = clamp((e.clientX - box.left - 10) / (box.width - 20), 0, 1) * current.duration;
  if (drag.side) moveTrim(drag.side, Math.round(t * 1000) / 1000);
  else {
    cursor = clamp(t, cfg.start, cfg.end);
    progress();
  }
}
$('waveBox').onpointerdown = (e) => {
  if (!current || e.button !== 0) return;
  follows = false;
  drag = { side: e.target.dataset.side, resume: active };
  stop();
  $('waveBox').setPointerCapture(e.pointerId);
  point(e);
};
$('waveBox').onpointermove = (e) => {
  if (drag && current) point(e);
};
$('waveBox').onlostpointercapture = () => {
  if (drag?.resume && !drag.side) play();
  drag = null;
};

new ResizeObserver(draw).observe($('waveBox'));
click('saveEdit', async () => {
  if (!current) return;
  const it = current,
    settings = { ...cfg };
  await api('annotate', { id: it.id, project: it.view_project, data: { edit: settings } });
  it.edit = settings;
  if (it === current && JSON.stringify(cfg) === JSON.stringify(settings)) {
    localStorage.removeItem(draftKey(it));
    $('saveEdit').classList.remove('dirty');
  }
  toast('剪辑已保存到 ' + proj(it.view_project));
});
function exportModal() {
  if (!current) return;
  const item = current,
    settings = { ...cfg };
  stop();
  const name = item.title
    .replace(/[/\\:\x00-\x1f<>|?*"]/g, '_')
    .replace(/^\.+|\.+$/g, '')
    .slice(0, 60);
  modal(
    '导出 WAV',
    '<div class="text">选区 ' +
      (cfg.end - cfg.start).toFixed(3) +
      ' s · 淡入 ' +
      cfg.fade_in +
      ' ms · 淡出 ' +
      cfg.fade_out +
      ' ms<br>增益 ' +
      cfg.gain_db +
      ' dB' +
      (cfg.normalize ? ' · 峰值归一化 −1 dBFS' : '') +
      '</div>' +
      '<label>文件名<input id="fileName" maxlength="64" type="text" value="' +
      esc(name) +
      '"></label><label>导出项目<select id="exportProject">' +
      selectOptions(item.view_project) +
      '</select></label>' +
      '<div class="fields"><label>采样率<select id="rate"><option value="44100">44.1 kHz</option><option value="48000">48 kHz</option></select></label><label>声道<select id="channels"><option value="2">立体声</option><option value="1">单声道</option></select></label></div>' +
      '<p>当前剪辑来自 ' +
      esc(proj(item.view_project)) +
      '，切换导出目录不改变剪辑。输出 16 位 PCM WAV 和 JSON，遇到同名文件自动编号。</p><div class="text mono" id="location"></div><button id="saveAudio" class="primary">' +
      icon('export') +
      '确认导出</button>'
  );
  $('rate').value = String(item.sample_rate === 44100 ? 44100 : 48000);
  $('channels').value = String(item.channels);
  $('exportProject').onchange = () =>
    ($('location').textContent = 'exports/' + proj($('exportProject').value) + '/');
  $('exportProject').onchange();
  click('saveAudio', async () => {
    $('saveAudio').disabled = true;
    try {
      const result = await api('export', {
        id: item.id,
        edit_project: item.view_project,
        project: $('exportProject').value,
        name: $('fileName').value.trim(),
        settings: { ...settings, rate: +$('rate').value, channels: +$('channels').value },
      });
      modal(
        '已导出 WAV',
        '<div class="text mono">' +
          esc(result.path) +
          '</div><p>' +
          result.settings.duration.toFixed(3) +
          ' s · ' +
          result.settings.sample_rate +
          ' Hz · ' +
          result.settings.peak_db.toFixed(1) +
          ' dBFS' +
          (result.settings.attenuation_db
            ? ' · 为防削波衰减 ' + result.settings.attenuation_db.toFixed(2) + ' dB'
            : '') +
          '</p><button class="primary" id="locate">' +
          icon('folder') +
          '在访达中显示</button>'
      );
      click('locate', () => api('reveal', { id: result.id }));
      await refresh(true);
    } finally {
      if ($('saveAudio')) $('saveAudio').disabled = false;
    }
  });
}
click('export', exportModal);
click('history', async () => {
  state.history = await api('history');
  const past = state.history;
  modal(
    '导出记录',
    '<button class="soft" id="revealExports">' +
      icon('folder') +
      '打开导出目录</button>' +
      (state.history
        .map(
          (r) =>
            '<div class="modalLine"><div><b class="itemTitle">' +
            esc(r.name) +
            '</b><small>' +
            esc(proj(r.project)) +
            ' · ' +
            when(r.created) +
            ' · ' +
            r.settings.duration.toFixed(2) +
            ' s</small></div><div class="spacer"></div><button class="icon" data-restore="' +
            r.id +
            '" title="复用剪辑设置">' +
            icon('reuse') +
            '</button><button class="icon" data-reveal="' +
            r.id +
            '" title="在访达中显示">' +
            icon('folder') +
            '</button></div>'
        )
        .join('') || '<p>还没有导出记录。选择音效并点击「导出 WAV」，文件会按项目分目录保存。</p>')
  );
  click('revealExports', () => api('reveal', {}));
  body
    .querySelectorAll('[data-reveal]')
    .forEach((b) => (b.onclick = () => api('reveal', { id: b.dataset.reveal }).catch(report)));
  body.querySelectorAll('[data-restore]').forEach(
    (b) =>
      (b.onclick = safe(async () => {
        const r = past.find((x) => x.id === b.dataset.restore);
        panel.close();
        if (r.edit_project != null && ![...state.projects, ''].includes(r.edit_project)) {
          return toast('原剪辑项目已不可用，请先检查项目关联', true);
        }
        if (r.edit_project != null && scope !== all && scope !== r.edit_project)
          await setScope(r.edit_project);
        if (!(await choose(r.item_id, r.edit_project ?? undefined))) return;
        for (const k of Object.keys(defaults(current)))
          if (r.settings[k] !== undefined) cfg[k] = r.settings[k];
        cursor = cfg.start;
        sync();
        toast('已载入导出时的设置，保存剪辑后才会更新项目');
      }))
  );
});
