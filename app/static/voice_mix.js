'use strict';

// Keep all five listening modes on the same clock. Edits only invalidate a
// local preview. Explicit saves add immutable versions outside the asset list.
async function openVoiceMix(item) {
  const dlg = $('mixDialog');
  if (dlg.open) return;
  const modes = { dry: '干声', bed: '背景', direct: '直混', mix: '背景避让', mono: '单声道' };
  const { live, run, cleanup } = workshop(
    dlg,
    item,
    `
  <div class="modalHeading"><h2 id="mixTitle">战场混音</h2><button id="closeMix" data-close class="icon" aria-label="关闭混音">${icon('close')}</button></div>
  <p class="workIntro"><b>${esc(item.speech.profile.name)} · ${item.duration.toFixed(2)} s</b>　${esc(item.prompt)}</p>
  <div class="mixFields two">
    <label>本句记录<select id="mixVersions" disabled></select></label>
    <label>套用本项目的背景<select id="mixBeds" disabled></select></label>
  </div>
  <div class="mixBody">
    <section class="mixControls">
      <div class="trackName"><b>${icon('mic')}人声</b><span id="mixLength" class="voiceN"></span></div>
      <div class="mixFields four">
        <label>增益 · dB<input id="mixGain" type="number" min="-24" max="12" step="any" value="0"></label>
        <label>起点 · ms<input id="mixAt" type="number" min="0" max="10000" value="300"></label>
        <label>尾声 · ms<input id="mixTail" type="number" min="0" max="10000" value="700"></label>
        <label title="仅在人声期间降低背景音量，填 0 可关闭">避让 · dB<input id="mixDuck" type="number" min="0" max="24" step="any" value="6"></label>
      </div>
      <div class="trackName"><b>${icon('music')}配乐与音效</b><span id="mixCount" class="voiceN"></span></div>
      <div id="mixLayers"></div>
    </section>
    <section class="mixPicker">
      <div class="trackName"><b>添加轨道</b><button id="importLayer" class="plain small">导入 WAV</button><input type="file" id="layerFile" accept=".wav,audio/wav" hidden></div>
      <input type="search" id="mixSearch" placeholder="搜索名称、提示词或 ID" maxlength="256" aria-label="搜索背景素材">
      <div class="workHint">本项目与通用素材 · 最多 6 轨</div>
      <div id="mixResults"></div>
    </section>
  </div>
  <div class="workBottom">
    <div id="mixModes">${Object.entries(modes)
      .map(
        ([k, v]) =>
          `<button class="soft small" data-mix-mode="${k}" aria-pressed="${k === 'mix'}">${v}</button>`
      )
      .join('')}</div>
    <div class="workPlay"><audio id="mixAudio" preload="metadata" controls></audio><a id="mixDownload" hidden download>下载 WAV</a></div>
    <div id="mixStats" role="status" class="workHint"></div>
    <div class="workRow"><input type="text" id="mixName" maxlength="80" placeholder="试听版本名称（可选）" aria-label="混音名称"><button class="primary" id="saveMix" disabled>${icon('save')}另存五轨</button></div>
  </div>`
  );
  const { id: uid, project: owner } = item;
  const player = $('mixAudio'),
    download = $('mixDownload'),
    search = $('mixSearch');
  const sources = new Map(),
    urls = new Map();
  const fields = { voice_db: 'mixGain', voice_at_ms: 'mixAt', tail_ms: 'mixTail', duck_db: 'mixDuck' };
  const defaults = {
    voice_db: 0,
    voice_at_ms: Math.min(300, Math.floor((30 - item.duration) * 1000)),
    tail_ms: Math.max(0, Math.min(700, Math.floor((30 - item.duration) * 1000) - 300)),
    duck_db: 6,
    layers: [],
  };
  let versions = [],
    layers = [],
    record = null,
    mode = 'mix',
    loading = false,
    saving = false;
  let refreshTimer,
    findTimer,
    lastPlay = 0,
    lastFind = 0;
  const numbers = () => Object.fromEntries(Object.entries(fields).map(([k, id]) => [k, $(id).valueAsNumber]));
  const recipe = () => ({
    id: uid,
    project: owner,
    name: $('mixName').value.trim() || '战场试听',
    ...numbers(),
    layers: layers.map((r) => ({ ...r })),
  });
  const duration = () => Math.round(item.duration * 1000) + numbers().voice_at_ms + numbers().tail_ms;
  const valid = () =>
    !!layers.length &&
    ![...dlg.querySelectorAll('input[type=number]')].some((v) => v.value === '' || !v.validity.valid) &&
    duration() <= 30000;
  function stop() {
    ++lastPlay;
    clearTimeout(refreshTimer);
    player.pause();
    player.removeAttribute('src');
    player.load();
    delete player.dataset.mode;
    download.hidden = true;
    for (const url of urls.values()) URL.revokeObjectURL(url);
    urls.clear();
  }
  cleanup.push(() => {
    stop();
    clearTimeout(findTimer);
  });
  const buttons = () => dlg.querySelectorAll('[data-mix-mode]');
  function update() {
    const ms = duration();
    $('mixLength').textContent = Number.isFinite(ms) ? (ms / 1000).toFixed(2) + ' s' : '—';
    $('mixCount').textContent = layers.length + ' / 6';
    $('saveMix').disabled = saving || loading || !valid() || !!record;
    buttons().forEach((b) => {
      b.disabled = loading || !valid();
      b.setAttribute('aria-pressed', String(mode === b.dataset.mixMode));
    });
    dlg.querySelectorAll('[data-add-layer]').forEach((b) => (b.disabled = loading || layers.length >= 6));
    $('importLayer').disabled = loading || layers.length >= 6;
    $('mixVersions').disabled = $('mixBeds').disabled = loading || saving;
    let status = '试听共用峰值余量。保存后可切换五种版本，原录音不变。';
    if (!layers.length) status = '添加背景后，可在同一位置切换干声、直混与避让版。';
    else if (!valid())
      status = ms > 30000 ? '包含前后留白的总时长不能超过 30 秒。' : '请检查增益、入点和起点是否在范围内。';
    else if (record) {
      const s = record.stats;
      const diff = (v) => (v == null ? '无叠加' : v.toFixed(1) + ' dB');
      status = `人声相对背景电平　直混 ${diff(s.direct_margin_db)}　→　避让 ${diff(s.mix_margin_db)}。共用衰减 ${s.attenuation_db.toFixed(1)} dB。能量差仅供定位，咬字请复听。`;
    }
    $('mixStats').textContent = status;
  }
  async function listen(next, autoplay = false) {
    if (!valid() || !live()) return;
    clearTimeout(refreshTimer);
    mode = next;
    update();
    const token = ++lastPlay;
    const pos = player.ended ? 0 : player.currentTime;
    const playing = autoplay || !player.paused;
    const version = record?.version;
    player.pause();
    if (!urls.has(next)) {
      const blob = version
        ? await api(
            'voices/mixes/' + version + '?' + new URLSearchParams({ project: owner, mode: next }),
            null,
            true
          )
        : await api('voices/mix/preview', { ...recipe(), mode: next }, true);
      if (!live() || token !== lastPlay) return;
      urls.set(next, URL.createObjectURL(blob));
    }
    const url = urls.get(next);
    if (player.src !== url) {
      player.src = url;
      player.currentTime = pos;
    }
    player.dataset.mode = next;
    download.href = url;
    download.download = 'SoundBench-' + uid + '-' + (version || 'preview') + '-' + next + '.wav';
    download.hidden = false;
    if (playing) await player.play();
  }
  function change() {
    stop();
    record = null;
    $('mixVersions').value = '';
    update();
    if (valid())
      refreshTimer = setTimeout(
        run(() => listen(mode)),
        280
      );
  }
  function display() {
    const host = $('mixLayers');
    host.innerHTML =
      layers
        .map((row, i) => {
          const src = sources.get(row.id);
          return `<div class="layerCard">
      <div class="trackName"><strong>${pad(i + 1)} · ${esc(src.title)}</strong><small>${src.duration.toFixed(1)} s</small><button class="icon" data-remove-layer aria-label="移除第 ${i + 1} 轨">${icon('close')}</button></div>
      <div class="mixFields four">
        <label>类型<select data-role><option value="music">配乐</option><option value="effect">音效</option></select></label>
        <label>增益 · dB<input data-value="gain_db" type="number" min="-48" max="12" step="any" value="${row.gain_db}"></label>
        <label title="相对于整段混音开始的时间">起点 · ms<input data-value="at_ms" type="number" min="0" max="29999" value="${row.at_ms}"></label>
        <label title="从素材的此处开始播放">入点 · ms<input data-value="start_ms" type="number" min="0" max="${Math.ceil(src.duration * 1000) - 1}" value="${row.start_ms}"></label>
      </div></div>`;
        })
        .join('') || '<div class="workHint emptyTracks">选择已有素材，或从本机导入 WAV。</div>';
    host.querySelectorAll('.layerCard').forEach((card, i) => {
      const role = card.querySelector('select');
      role.value = layers[i].role;
      role.oninput = () => {
        layers[i].role = role.value;
        change();
      };
      card.querySelectorAll('input').forEach(
        (el) =>
          (el.oninput = () => {
            layers[i][el.dataset.value] = el.valueAsNumber;
            change();
          })
      );
      card.querySelector('[data-remove-layer]').onclick = () => {
        layers.splice(i, 1);
        display();
        change();
      };
    });
  }
  function add(sound) {
    if (!live() || layers.length >= 6 || loading || saving) return;
    sources.set(sound.id, sound);
    const music = sound.type === 'music';
    layers.push({
      id: sound.id,
      role: music ? 'music' : 'effect',
      at_ms: 0,
      start_ms: 0,
      gain_db: music ? -12 : -3,
    });
    display();
    change();
  }
  async function find() {
    const token = ++lastFind;
    const pages = await Promise.all(
      (owner ? [owner, ''] : ['']).map((project) =>
        api(
          'items?' + new URLSearchParams({ project, q: search.value.trim(), usage: 'background', limit: 30 })
        )
      )
    );
    if (!live() || lastFind !== token) return;
    const items = [...new Map(pages.flatMap((p) => p.items).map((v) => [v.id, v])).values()];
    const host = $('mixResults');
    host.innerHTML =
      items
        .map(
          (v) => `<button data-add-layer="${v.id}" aria-label="添加 ${esc(v.title)}">
      <span>${esc(v.title)}<small>${v.type === 'music' ? '配乐' : '音效'} · ${v.project ? '本项目' : '通用'} · ${v.duration.toFixed(1)} s</small></span>
      <b>＋</b></button>`
        )
        .join('') || '<span class="workHint">暂无匹配素材。</span>';
    host.querySelectorAll('button').forEach((btn, i) => {
      btn.onclick = () => add(items[i]);
    });
    update();
  }
  function history() {
    const options = (rows) =>
      rows
        .map((r) =>
          option(r.version, r.recipe.name + ' · ' + when(r.created) + ' · ' + r.version.slice(0, 4))
        )
        .join('');
    $('mixVersions').innerHTML =
      option('', '新建配方') + options(versions.filter((v) => v.recipe.id === uid));
    $('mixBeds').innerHTML = option('', '选择一组配乐与音效') + options(versions);
  }
  async function use(rec, same = true) {
    loading = true;
    stop();
    update();
    const settings = rec?.recipe || defaults;
    dlg.querySelector('.mixBody').inert = true;
    try {
      await Promise.all(
        settings.layers.map(async (row) => {
          if (!sources.has(row.id)) sources.set(row.id, await api('items/' + row.id));
        })
      );
      if (!live()) return;
      record = same ? rec : null;
      layers = settings.layers.map((r) => ({ ...r }));
      for (const [key, id] of Object.entries(fields)) $(id).value = settings[key];
      if (rec && !same) {
        $('mixTail').value = clamp(
          Math.round(rec.stats.duration_ms - item.duration * 1000 - settings.voice_at_ms),
          0,
          10000
        );
      }
      $('mixName').value = rec?.recipe.name || '';
      $('mixVersions').value = record?.version || '';
      $('mixBeds').value = '';
      display();
    } finally {
      loading = false;
      if (live()) {
        dlg.querySelector('.mixBody').inert = false;
        update();
      }
    }
    if (live() && valid()) await listen(mode);
  }
  search.oninput = () => {
    lastFind++;
    clearTimeout(findTimer);
    findTimer = setTimeout(run(find), 160);
  };
  $('importLayer').onclick = () => $('layerFile').click();
  $('layerFile').onchange = run(async (e) => {
    const file = e.target.files?.[0];
    if (!file) return;
    e.target.value = '';
    const title = file.name.replace(/\.wav$/i, '').slice(0, 80) || '背景素材';
    const asset = await api('import?' + new URLSearchParams({ project: owner, title, usage: 'game' }), file);
    if (!live()) return;
    search.value = '';
    add(asset);
    await find();
  });
  for (const id of Object.values(fields)) $(id).oninput = change;
  $('mixName').oninput = () => {
    record = null;
    $('mixVersions').value = '';
    update();
  };
  $('mixVersions').onchange = run((e) => use(versions.find((r) => r.version === e.target.value)));
  $('mixBeds').onchange = run((e) => {
    if (e.target.value)
      return use(
        versions.find((r) => r.version === e.target.value),
        false
      );
  });
  buttons().forEach((b) => (b.onclick = run(() => listen(b.dataset.mixMode, true))));
  $('saveMix').onclick = run(async () => {
    if (!valid() || record || saving || loading) return;
    saving = true;
    clearTimeout(refreshTimer);
    const form = dlg.querySelector('.mixBody');
    form.inert = true;
    $('mixName').disabled = true;
    update();
    try {
      const saved = await api('voices/mix', recipe());
      if (!live()) return;
      versions.unshift(saved);
      history();
      await use(saved);
    } finally {
      saving = false;
      if (live()) {
        form.inert = false;
        $('mixName').disabled = false;
        update();
      }
    }
  });
  await run(async () => {
    loading = true;
    update();
    versions = await api('voices/mixes?' + new URLSearchParams({ project: owner }));
    if (!live()) return;
    history();
    await Promise.all([find(), use(versions.find((v) => v.recipe.id === uid))]);
  })();
}
