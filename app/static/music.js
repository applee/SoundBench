'use strict';
async function musicDesk(project, id) {
  const creation = () => address('', { project, create: 'music' });
  if (!id) {
    const first = (await api(address('api/items', { project, usage: 'music', limit: 1 }).slice(5))).items[0];
    if (!first) {
      view.innerHTML = `<div class="card deskEmpty">${icon('music')}<h2>准备第一段配乐</h2><p>导入已有的 WAV，或用本地模型生成器乐。之后可以设置循环区，试听接缝并导出分段。</p><div class="hrow">
    <a class="button soft" href="${esc(address('', { project, usage: 'music' }))}">导入或选择音乐</a>
    <a class="button primary" href="${esc(creation())}">生成背景音乐</a></div></div>`;
      return;
    }
    id = first.id;
  }
  const item = await api(itemURL(id, project));
  project = item.view_project;
  deskLinks(project, id);
  const ctx = { id, project },
    url = 'api/music/' + id;
  const getHistory = () => api(address(url, { project }).slice(5));
  const total = item.duration,
    rate = item.sample_rate;
  if (total < 0.05) return deskEmpty('片段太短', '请选择至少 50 毫秒的音乐素材。');
  const [history, wave] = await Promise.all([getHistory(), api('peaks/' + id + '?bins=8192')]);
  const local = 'cue:' + project + ':' + id;
  let saved = history,
    plan,
    dirty = false,
    activePart = 'loop',
    cursor = 0,
    version = 0,
    refreshTimer,
    previewToken = 0,
    raw = false;
  const time = (t) => {
    const ms = Math.round(t * 1000);
    return (
      String(Math.floor(ms / 60000)).padStart(2, '0') +
      ':' +
      String(Math.floor(ms / 1000) % 60).padStart(2, '0') +
      '.' +
      String(ms % 1000).padStart(3, '0')
    );
  };
  const parts = { intro: '前奏', loop: '循环', outro: '尾奏', seam: '接缝', full: '整曲' };
  const initial = history.settings || {
    start: 0,
    end: total,
    crossfade_ms: 0,
    grid: 0,
    gain_db: 0,
    meter: item.music?.meter || '4/4',
    bpm: item.music?.bpm,
    notes: '',
  };
  const value = (s) => (s === total ? String(total) : String(+fmt(s, 9)));
  const draft = localValue(local, null);
  const methods = {
    pre: '使用循环前的原声过渡，保留循环长度',
    post: '使用循环后的原声过渡，保留循环长度',
    cut: '按标记直接切分，未做交叉淡化',
    overlap: '前后余量不足，已在循环内重叠。实际循环会缩短',
  };
  view.innerHTML = `<div class="deskTitle">
   <div class="shrink"><p class="eyeline">${esc(proj(project))} / 配乐台 · ${fmt(rate / 1000, 1)} kHz · ${item.channels === 2 ? '立体声' : '单声道'}</p>
   <h1>${esc(item.title)}</h1></div><div class="spacer"></div>
   <button id="pickSong" class="soft">${icon('search')}切换素材</button>
   <a href="${esc(creation())}" class="button soft">${icon('magic')}生成音乐</a></div>
 <div class="split scoreGrid">
  <div class="vcol">
   <section class="card pad scoreEditor">
    <div class="hrow scoreTools">
     <button class="roundPlay" id="scorePlay" title="播放或暂停 · 空格">${icon('play')}</button>
     <button class="icon" id="scoreHome" title="回到起点">${icon('rewind')}</button>
     <div><output class="timeDisplay" id="scoreTime">00:00.000</output> <span class="sub">/ ${time(total)}</span></div>
     <div class="spacer"></div>
     <div class="seg" id="arrangeMode">
       <button data-mode="full" title="整曲播放一遍">整曲</button><button data-mode="loop" class="on">${icon('loop')}循环区</button>
     </div>
    </div>
    <div class="sectionRail" id="scoreRail"></div>
    <div id="scoreWave">
      <canvas id="scoreCanvas" aria-label="音乐波形。点击定位，拖动左右标记调整循环区"></canvas>
      <button class="loopGrip" id="scoreStart" title="循环起点，可用左右键微调" aria-label="循环起点"><i></i></button>
      <button class="loopGrip" id="scoreEnd" title="循环终点，可用左右键微调" aria-label="循环终点"><i></i></button>
      <div id="scoreHead"></div>
    </div>
    <div class="hrow scoreBelow">
      <button class="plain small" id="setIn">设为起点</button><button class="plain small" id="setOut">设为终点</button>
      <button class="plain small" id="allCue">选全曲</button>
      <div class="spacer"></div>
      <button class="soft" id="previewSeam">${icon('wave')}试听接缝</button>
    </div>
    <div class="scoreFields">
      ${numberField('loopStart', '循环起点 · s', 0, 0, total)}
      ${numberField('loopEnd', '循环终点 · s', total, 0, total)}
      ${numberField('crossfade', '交叉淡化 · ms', 0, 0, 5000, 1)}
      ${numberField('scoreGain', '总增益 · dB', 0, -48, 12, 0.5)}
    </div>
    <div class="hrow scoreSummary"><span class="sub" id="blendInfo"></span><div class="spacer"></div><label class="checkrow"><input type="checkbox" id="bypassCue">试听原始接缝</label></div>
   </section>
   <section class="card pad">
    <div class="hrow"><h2>节拍参考</h2><span class="badge" id="barCount"></span>
     <div class="spacer"></div><button class="soft" id="snapBars">对齐整小节</button></div>
    <div class="scoreFields tempoFields">
     ${numberField('scoreTempo', 'BPM · 四分音符', '', 30, 240, 0.1, 'placeholder="未指定"')}
     <label>拍号<select id="scoreMeter">${['4/4', '3/4', '2/4', '6/8', 'free'].map((x) => option(x, x === 'free' ? '自由' : x)).join('')}</select></label>
     ${numberField('beatOrigin', '第一拍 · s', 0, 0, total)}
     <button class="soft" id="beatHere">当前位置为第一拍</button>
    </div>
    <p class="sub">网格依据填写的速度和拍号绘制。模型可能偏离目标节奏，请用实际声音校准。</p>
    <div class="hrow overlayRow"><h2>叠加试听</h2>
     <button class="soft" id="pickOverlay">${icon('plus')}选择音效</button>
     <div class="spacer"></div><button class="soft" id="triggerFX" disabled>${icon('play')}触发音效</button></div>
    <p class="sub" id="overlayInfo">播放配乐时触发项目音效，检查是否互相遮盖。音效不会写入分段。</p>
   </section>
  </div>
  <aside class="vcol">
    <section class="card pad">
      <div class="hrow"><h2>游戏分段</h2><span class="spacer"></span><span id="cueState" class="sub"></span></div>
      <div id="cueParts"></div>
      <label>制作备注<textarea id="scoreNote" rows="3" maxlength="1000" placeholder="例如，第 5 小节开始循环"></textarea></label>
      <div class="hrow cueButtons"><button id="saveCue" class="soft">${icon('save')}保存标记</button>
       <button id="exportCue" class="primary">${icon('export')}导出分段</button></div>
      <p class="sub" id="cueMessage"></p>
      <p class="sub">导出非空分段和清单，每次生成独立目录。保留原声和旧版本。</p>
    </section>
    <section class="card pad"><div class="hrow"><h2>导出记录 <span class="badge" id="musicCount"></span></h2></div><div id="musicExports"></div></section>
  </aside>
 </div>`;
  const fields = {
    start: 'loopStart',
    end: 'loopEnd',
    crossfade_ms: 'crossfade',
    gain_db: 'scoreGain',
    grid: 'beatOrigin',
    meter: 'scoreMeter',
    bpm: 'scoreTempo',
    notes: 'scoreNote',
  };
  function fill(s) {
    for (const [k, el] of Object.entries(fields))
      $(el).value = typeof s[k] === 'number' ? value(s[k]) : (s[k] ?? '');
  }
  function read() {
    const settings = {};
    for (const [k, el] of Object.entries(fields)) {
      if (k === 'bpm' && !$(el).value) {
        settings.bpm = null;
        continue;
      }
      settings[k] = $(el).type === 'number' ? val(el) : $(el).value;
    }
    return settings;
  }
  fill(draft?.token === saved.token ? draft.settings : initial);
  dirty = draft?.token === saved.token;
  if (draft && !dirty) toast('已载入较新的项目设置，旧浏览器草稿未应用');
  const grid = () => ({
    start: +$('loopStart').value,
    end: +$('loopEnd').value,
    bar:
      (60 * ({ '4/4': 4, '3/4': 3, '2/4': 2, '6/8': 3 }[$('scoreMeter').value] || 0)) /
      +$('scoreTempo').value,
    origin: +$('beatOrigin').value,
  });
  const canvas = $('scoreCanvas');
  function paint() {
    const { start: s, end: e, bar, origin } = grid();
    const w = canvas.clientWidth,
      h = canvas.clientHeight,
      dpr = devicePixelRatio || 1;
    if (!w || !h) return;
    canvas.width = Math.round(w * dpr);
    canvas.height = Math.round(h * dpr);
    const g = canvas.getContext('2d'),
      sx = clamp(s / total, 0, 1),
      ex = clamp(e / total, 0, 1);
    g.scale(dpr, dpr);
    g.fillStyle = '#111419';
    g.fillRect(0, 0, w, h);
    g.fillStyle = '#16302d';
    g.fillRect(w * sx, 0, w * (ex - sx), h);
    if (Number.isFinite(bar) && bar > 0) {
      const stride = Math.max(1, Math.ceil((9 * total) / w / bar));
      g.fillStyle = '#8ddcc32d';
      for (let i = origin % bar; i < total; i += bar * stride)
        g.fillRect(Math.floor((w * i) / total), 24, 1, h - 24);
    }
    g.font = '11px Menlo,monospace';
    g.fillStyle = '#aab4be';
    const labels = Math.max(2, Math.floor(w / 90));
    for (let i = 0; i <= labels; i++) {
      const x = (i / labels) * w;
      g.textAlign = i === 0 ? 'left' : i === labels ? 'right' : 'center';
      g.fillText(total > 30 ? time((i / labels) * total).slice(0, 5) : fmt((i / labels) * total, 2), x, 16);
    }
    const bins = wave.peaks,
      n = Math.floor(w / 2.5),
      peak = Math.max(0.0001, ...bins);
    for (let j = 0; j < n; j++) {
      const t = j / n;
      let v = 0;
      for (let b = Math.floor(t * bins.length); b < Math.ceil(((j + 1) / n) * bins.length); b++)
        v = Math.max(v, bins[b]);
      const size = Math.max(0.6, ((h - 47) / 2) * (v / peak) ** 0.7);
      g.fillStyle = t < sx ? '#e5ad74' : t < ex ? '#68d6bf' : '#a699d7';
      g.fillRect(w * t, h / 2 + 9 - size, Math.max(1, w / n - 0.85), size * 2);
    }
    $('scoreStart').style.left = sx * 100 + '%';
    $('scoreEnd').style.left = ex * 100 + '%';
    $('scoreRail').innerHTML = [
      ['intro', sx],
      ['loop', ex - sx],
      ['outro', 1 - ex],
    ]
      .map(([k, v]) => `<span class="${k}" style="width:${100 * v}%">${v * w > 48 ? parts[k] : ''}</span>`)
      .join('');
    $('snapBars').disabled = !(Number.isFinite(bar) && bar > 0 && bar <= total);
  }

  const offsetOf = (part, p) =>
    part === 'loop'
      ? (p.first + (p.method === 'overlap' ? p.blend_frames : 0)) / p.rate
      : part === 'outro'
        ? p.last / p.rate
        : 0;
  let ac,
    source,
    soundStart = 0,
    frame = 0,
    held = 0,
    fx,
    fxItem,
    cache;
  const context = async () => {
    if (!ac) {
      try {
        ac = new AudioContext({ sampleRate: rate });
      } catch {
        ac = new AudioContext();
      }
    }
    if (ac.state !== 'running') await ac.resume();
    return ac;
  };
  function cursorAt(t) {
    cursor = clamp(t, 0, total);
    $('scoreTime').textContent = time(cursor);
    $('scoreHead').style.left = (cursor / total) * 100 + '%';
  }
  function sync() {
    $('scorePlay').innerHTML = icon(source ? 'pause' : 'play');
    $('scorePlay').dataset.playing = String(!!source);
    view
      .querySelectorAll('[data-mode]')
      .forEach((el) => el.classList.toggle('on', el.dataset.mode === activePart));
    $('previewSeam').classList.toggle('selected', activePart === 'seam');
    view
      .querySelectorAll('[data-part]')
      .forEach((el) => el.classList.toggle('listening', el.dataset.part === activePart));
  }
  function halt(reset = false) {
    ++previewToken;
    cancelAnimationFrame(frame);
    if (source) {
      source.onended = null;
      source.stop();
      source.disconnect();
      source = null;
    }
    if (reset) held = 0;
    $('scorePlay').removeAttribute('aria-busy');
    sync();
  }
  async function play(which = activePart, offset = 0) {
    halt(true);
    const check = previewToken;
    activePart = which;
    sync();
    $('scorePlay').setAttribute('aria-busy', 'true');
    try {
      const audio = await context();
      if (check !== previewToken) return;
      const settings = read();
      if (raw) settings.crossfade_ms = 0;
      const key = JSON.stringify([settings, which]);
      if (cache?.key !== key) {
        const args = { ...ctx, settings };
        const [blob, p] = await Promise.all([
          api('music/preview', { ...args, part: which }, true),
          api('music/plan', args),
        ]);
        if (check !== previewToken) return;
        const buffer = await audio.decodeAudioData(await blob.arrayBuffer());
        if (check !== previewToken) return;
        cache = { key, buffer, p };
      }
      const { buffer, p } = cache;
      source = audio.createBufferSource();
      source.buffer = buffer;
      source.connect(audio.destination);
      source.loop = which === 'loop';
      source.onended = () => {
        if (check !== previewToken) return;
        source.disconnect();
        source = null;
        held = 0;
        sync();
        cancelAnimationFrame(frame);
        cursorAt(which === 'seam' ? p.first / rate : which === 'intro' ? p.first / rate : total);
      };
      const start = offset >= buffer.duration ? 0 : Math.max(0, offset);
      soundStart = audio.currentTime - start;
      source.start(0, start);
      sync();
      function tick() {
        if (!source || check !== previewToken) return;
        const delta = Math.max(0, audio.currentTime - soundStart);
        held = source.loop ? delta % buffer.duration : delta;
        const t =
          which === 'seam'
            ? held < buffer.duration / 2
              ? p.last / rate + held - buffer.duration / 2
              : offsetOf('loop', p) + held - buffer.duration / 2
            : which === 'full' && p.method === 'overlap' && held >= p.first / rate
              ? held + p.blend_frames / rate
              : offsetOf(which, p) + held;
        cursorAt(t);
        frame = requestAnimationFrame(tick);
      }
      tick();
    } finally {
      if (check === previewToken) $('scorePlay').removeAttribute('aria-busy');
    }
  }
  function toggle() {
    return source || $('scorePlay').hasAttribute('aria-busy') ? halt() : play(activePart, held);
  }
  click('scorePlay', toggle);
  click('scoreHome', () => {
    halt(true);
    cursorAt(activePart === 'loop' ? grid().start : 0);
  });
  each(view, '[data-mode]', (b) => {
    const running = !!source;
    halt(true);
    activePart = b.dataset.mode;
    cursorAt(activePart === 'loop' ? grid().start : 0);
    sync();
    if (running) return play();
  });
  click('previewSeam', () => play('seam'));
  $('bypassCue').onchange = safe(() => {
    raw = $('bypassCue').checked;
    return play('seam');
  });
  click('pickOverlay', () =>
    assetPicker(
      project,
      async (it) => {
        if (it.duration > 20) throw Error('请选取 20 秒以内的短音效');
        if (fx) fx.pause();
        fx = new Audio('/api/audio/' + it.id);
        fxItem = it;
        fx.preload = 'auto';
        $('overlayInfo').textContent = it.title + ' · ' + fmt(it.duration) + ' 秒，仅供试听';
        $('triggerFX').disabled = false;
      },
      '选择叠加试听的短音效'
    )
  );
  click('triggerFX', () => {
    if (fxItem) {
      fx.currentTime = 0;
      return fx.play();
    }
  });
  function renderPlan() {
    const p = plan;
    $('cueParts').innerHTML = ['intro', 'loop', 'outro']
      .map(
        (k) => `<button data-part="${k}" class="partRow ${k}" ${p.lengths[k] ? '' : 'disabled'}>
     <span>${icon('play')}${parts[k]}</span><strong>${p.lengths[k] ? time(p.lengths[k] / rate) : '—'}</strong></button>`
      )
      .join('');
    each(view, '[data-part]', (el) => play(el.dataset.part));
    $('blendInfo').textContent = methods[p.method];
    $('blendInfo').classList.toggle('warning', p.method === 'overlap');
    $('barCount').textContent = p.bars ? Number(p.bars.toFixed(3)) + ' 小节' : '未设节拍';
    $('cueState').textContent = dirty ? '浏览器草稿' : saved.token ? '已保存' : '未保存';
    $('cueMessage').textContent = '';
    sync();
  }
  function remember() {
    if (!dirty) return;
    try {
      localStorage.setItem(storageKey(local), JSON.stringify({ token: saved.token, settings: read() }));
    } catch {}
  }
  async function update() {
    const ticket = ++version;
    try {
      const p = await api('music/plan', { ...ctx, settings: read() });
      if (ticket !== version) return;
      plan = p;
      renderPlan();
    } catch (e) {
      if (ticket !== version) return;
      $('blendInfo').textContent = e.message;
      $('blendInfo').classList.add('warning');
      $('cueParts').replaceChildren();
      $('barCount').textContent = '请检查标记';
    }
  }
  function changed() {
    halt(true);
    dirty = true;
    cache = null;
    version++;
    remember();
    paint();
    $('cueState').textContent = '浏览器草稿';
    clearTimeout(refreshTimer);
    refreshTimer = setTimeout(update, 120);
  }
  for (const name of Object.values(fields)) {
    if (name === 'scoreNote')
      $(name).oninput = () => {
        dirty = true;
        remember();
        $('cueState').textContent = '浏览器草稿';
      };
    else $(name).onchange = changed;
  }
  function setPoint(which, t) {
    const { start, end } = grid();
    const next = which === 'loopStart' ? clamp(t, 0, end - 0.05) : clamp(t, start + 0.05, total);
    $(which).value = value(Math.round(next * rate) / rate);
    changed();
  }
  for (const [name, which] of [
    ['scoreStart', 'loopStart'],
    ['scoreEnd', 'loopEnd'],
  ]) {
    const handle = $(name);
    handle.onpointerdown = (e) => {
      if (e.button !== 0) return;
      const box = canvas.getBoundingClientRect(),
        v = +$(which).value;
      handle.setPointerCapture(e.pointerId);
      handle.onpointermove = (event) =>
        setPoint(which, v + ((event.clientX - e.clientX) / box.width) * total);
      handle.onlostpointercapture = () => {
        handle.onpointermove = null;
      };
    };
    handle.onkeydown = (e) => {
      if (e.key !== 'ArrowLeft' && e.key !== 'ArrowRight') return;
      e.preventDefault();
      setPoint(which, +$(which).value + (e.key === 'ArrowLeft' ? -1 : 1) * (e.shiftKey ? 0.1 : 0.001));
    };
  }
  canvas.onclick = safe((e) => {
    const x = canvas.getBoundingClientRect();
    const t = clamp(((e.clientX - x.left) / x.width) * total, 0, total);
    const running = !!source;
    halt(true);
    cursorAt(t);
    if (activePart !== 'loop' || t < grid().start || t >= grid().end) activePart = 'full';
    held = activePart === 'loop' ? t - grid().start : t;
    sync();
    if (running) return play(activePart, held);
  });
  click('setIn', () => setPoint('loopStart', cursor));
  click('setOut', () => setPoint('loopEnd', cursor));
  click('allCue', () => {
    $('loopStart').value = 0;
    $('loopEnd').value = total;
    changed();
  });
  click('beatHere', () => {
    $('beatOrigin').value = value(cursor);
    changed();
  });
  click('snapBars', () => {
    const { start, end, bar, origin } = grid();
    const left = Math.ceil(-origin / bar),
      right = Math.floor((total - origin + 1e-8) / bar);
    if (right <= left) throw Error('当前网格没有完整小节');
    const s = clamp(Math.round((start - origin) / bar), left, right - 1);
    const e = clamp(Math.round((end - origin) / bar), s + 1, right);
    $('loopStart').value = value(Math.max(0, origin + s * bar));
    $('loopEnd').value = value(Math.min(total, origin + e * bar));
    changed();
  });

  function exportsView() {
    $('musicCount').textContent = saved.exports.length;
    $('musicExports').innerHTML =
      saved.exports
        .map(
          (pack, i) => `<div class="songVersion">
    <div class="hrow"><b>${when(pack.created)}</b><div class="spacer"></div><button class="plain small" data-load="${i}">载入标记</button></div>
    <p>${fmt(pack.first / rate)} – ${fmt(pack.last / rate)} s · ${fmt(pack.settings.crossfade_ms, 1)} ms</p>
    <div class="hrow fileLinks">${['intro', 'loop', 'outro']
      .filter((k) => pack.parts[k])
      .map(
        (k) =>
          `<a title="下载 WAV" download="${id}-${k}.wav" href="${esc(address(url + '/' + pack.version + '/' + k, { project }))}">${parts[k]} ${icon('export')}</a>`
      )
      .join('')}
    <button class="plain small" data-folder="${i}" title="在访达中显示">${icon('folder')}</button></div>
    </div>`
        )
        .join('') || '<p class="sub">尚无分段包</p>';
    each(view, '[data-folder]', (b, i) =>
      api('reveal', { music: saved.exports[i].version, item: id, project })
    );
    each(view, '[data-load]', (b, i) => {
      if (dirty && !confirm('将当前标记替换成这一版？')) return;
      fill(saved.exports[i].settings);
      changed();
    });
  }
  click('saveCue', () =>
    working('saveCue', async () => {
      const settings = read();
      const rec = await api('music/save', { ...ctx, settings, expected: saved.token });
      saved.settings = rec.settings;
      saved.token = rec.token;
      dirty = JSON.stringify(settings) !== JSON.stringify(read());
      if (!dirty) localStorage.removeItem(storageKey(local));
      else remember();
      $('cueState').textContent = dirty ? '浏览器草稿' : '已保存';
      toast('已保存到 ' + proj(project));
    })
  );
  click('exportCue', () =>
    working('exportCue', async () => {
      const pack = await api('music/export', { ...ctx, settings: read() });
      saved.exports.unshift(pack);
      exportsView();
      $('cueMessage').textContent =
        '已导出 ' +
        Object.keys(pack.parts).length +
        ' 个 WAV' +
        (pack.reduction_db ? ' · 防削波降低 ' + fmt(pack.reduction_db, 1) + ' dB' : '');
      toast('音乐分段已导出');
    })
  );
  click('pickSong', () =>
    assetPicker(
      project,
      (it) => {
        location.href = address('music', { project, item: it.id });
      },
      '选择配乐或其他原声'
    )
  );
  document.addEventListener(
    'keydown',
    safe((e) => {
      if (!keyReady(e)) return;
      if (e.code === 'Space') {
        e.preventDefault();
        return toggle();
      }
      if (e.key.toLowerCase() === 'i') setPoint('loopStart', cursor);
      if (e.key.toLowerCase() === 'o') setPoint('loopEnd', cursor);
    })
  );
  new ResizeObserver(paint).observe(canvas);
  paint();
  exportsView();
  cursorAt(grid().start);
  await update();
}
