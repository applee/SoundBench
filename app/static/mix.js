'use strict';
async function mixDesk(project, id) {
  if (!id) {
    const first = (await api(address('api/items', { project, limit: 1 }).slice(5))).items[0];
    if (!first) return deskEmpty('先选择一条素材', '在素材库导入一段 WAV，再从详情打开合成台。');
    id = first.id;
  }
  const item = await api(itemURL(id, project));
  project = item.view_project;
  deskLinks(project, id);
  const context = { id, project };
  const audio = new Audio();
  const draft = 'mix:' + project + ':' + id;
  const detail = (version = '', wave = false) =>
    address('api/mixes/' + id + (version ? '/' + version : '') + (wave ? '/wave' : ''), { project });
  const read = (version) => api(detail(version).slice(5));
  const lib = new Map([[id, item]]);
  const names = { body: '撞击低频', air: '气流', line: '弦振' };
  const colors = ['#ff9453', '#5dccbd', '#9baaef', '#df9cdc', '#d5c479', '#73b9ec'];
  let db = await read(),
    version = '',
    recipe,
    source = 0,
    change = 0,
    busy = 0,
    dirty = false,
    playMode = 'mix',
    objectURL,
    undo = [],
    redo = [];
  const duration = () => recipe.duration || Math.max(0.01, ...recipe.layers.map((l) => l.at + l.length));
  const sample = (it) => ({
    kind: 'sample',
    id: it.id,
    at: 0,
    start: 0,
    speed: 1,
    length: Math.min(120, it.duration),
    gain_db: 0,
    pan: 0,
    fade_in: 0,
    fade_out: 0,
  });
  const base = () =>
    structuredClone(
      db.base?.recipe || { layers: [sample(item)], rate: 48000, channels: 2, gain_db: 0, duration: 0 }
    );
  const versionName = (v) => (v ? 'V' + (db.versions.find((r) => r.version === v)?.number || '?') : '原件');
  const dense = new Set();
  const cache = async (layers) => {
    await Promise.all(
      [...new Set(layers.map((v) => v.id).filter(Boolean))].map(async (k) => {
        if (!lib.has(k)) lib.set(k, await api(itemURL(k)));
        if (!dense.has(k)) {
          const it = lib.get(k);
          it.peaks = (
            await api('peaks/' + k + '?bins=' + clamp(Math.round(it.duration * 1200), 640, 8192))
          ).peaks;
          dense.add(k);
        }
      })
    );
  };
  const title = (row) => (row.id ? lib.get(row.id)?.title || '原声' : names[row.kind]);
  view.innerHTML = `<div class="deskTitle">
 <div class="shrink"><p class="eyeline">${esc(proj(project))} / ${esc(item.collection || '素材')} / 合成台</p>
 <h1>${esc(item.title)}</h1></div>
 <div class="spacer"></div><button class="soft" id="replaceMix">${icon('search')}切换素材</button>
 <a class="button soft" id="goPack" href="${esc(address('delivery', contextWithItem()))}">${icon('pack')}批量交付</a></div>
 <div class="split mixGrid">
 <div class="vcol">
 <section class="card mixHead">
  <div class="hrow transport">
   <button class="roundPlay" id="mixPlay" title="播放或暂停 · 空格">${icon('play')}</button>
   <button class="icon" id="mixZero" title="回到起点">${icon('rewind')}</button>
   <button class="icon" id="mixLoop" title="循环播放">${icon('loop')}</button>
   <output id="mixClock" class="timeDisplay">0.000</output><span class="sub" id="mixEnd"></span>
   <div class="spacer"></div><div class="seg" id="playSource"><button data-play="base" title="试听未改动的原件">A 原件</button><button data-play="mix" class="on">B 当前合成</button></div>
  </div>
  <div class="hrow mixActions"><h2>图层 <span class="badge" id="nlayers"></span></h2>
   <button id="addLayer" class="soft">${icon('plus')}添加图层</button>
   <div class="spacer"></div><button class="small plain" id="undoMix">撤销</button><button class="small plain" id="redoMix">重做</button>
  </div>
  <div id="trackWrap"><div id="tracks"></div></div>
  <div id="busBar" class="hrow"></div>
 </section>
 <section class="card pad" id="layerPanel"></section></div>
 <aside class="card pad" id="versions"></aside>
 </div>`;
  function contextWithItem() {
    return { item: id, project };
  }
  function stop() {
    busy++;
    audio.pause();
    audio.removeAttribute('src');
    audio.load();
    if (objectURL) {
      URL.revokeObjectURL(objectURL);
      objectURL = null;
    }
    syncPlayer();
  }
  function syncPlayer() {
    const active = !audio.paused;
    $('mixPlay').dataset.playing = String(active);
    $('mixPlay').innerHTML = icon(active ? 'pause' : 'play');
    $('mixClock').textContent = fmt(audio.currentTime);
    if ($('cursor')) $('cursor').style.left = clamp((audio.currentTime / duration()) * 100, 0, 100) + '%';
  }
  audio.ontimeupdate = audio.onpause = audio.onplay = audio.onended = syncPlayer;
  async function play(pos = 0) {
    const ticket = ++busy;
    if (!audio.getAttribute('src')) {
      if (playMode === 'base') audio.src = '/api/audio/' + id;
      else if (version && !dirty) audio.src = detail(version, true);
      else {
        const blob = await api('mix/preview', { ...context, recipe }, true);
        if (ticket !== busy) return;
        objectURL = URL.createObjectURL(blob);
        audio.src = objectURL;
      }
    }
    if (pos > 0) audio.currentTime = pos;
    await audio.play();
  }
  function toggle() {
    return audio.paused ? working('mixPlay', () => play()) : audio.pause();
  }
  async function compare(which) {
    const active = !audio.paused,
      t = audio.currentTime;
    stop();
    playMode = which;
    document
      .querySelectorAll('[data-play]')
      .forEach((b) => b.classList.toggle('on', b.dataset.play === which));
    if (active) await play(t);
  }
  click('mixPlay', toggle);
  click('mixZero', () => {
    audio.currentTime = 0;
    syncPlayer();
  });
  click('mixLoop', () => {
    $('mixLoop').classList.toggle('on', (audio.loop = !audio.loop));
  });
  each(view, '[data-play]', (b) => compare(b.dataset.play));
  click('replaceMix', () =>
    assetPicker(
      project,
      (v) => {
        location.href = address('mix', { project, item: v.id });
      },
      '切换合成素材'
    )
  );
  const currentCopy = () => ({ version, recipe: structuredClone(recipe), focus: source });
  function remember() {
    if (dirty)
      localStorage.setItem(
        storageKey(draft),
        JSON.stringify({ ...currentCopy(), note: $('mixNote')?.value || '' })
      );
    else localStorage.removeItem(storageKey(draft));
  }
  function changed(refresh = true) {
    stop();
    dirty = true;
    change++;
    if (playMode !== 'mix') compare('mix');
    remember();
    if (refresh) render();
    else {
      timeline();
      $('mixDuration').value = recipe.duration;
      const choice = $('versions').querySelector('.choice');
      if (choice) choice.hidden = true;
      $('mixNote').parentElement.firstChild.textContent = '草稿已保存在本机浏览器';
    }
  }
  function edit(fn, refresh = true) {
    const before = currentCopy();
    fn();
    undo.push(before);
    if (undo.length > 50) undo.shift();
    redo = [];
    changed(refresh);
  }
  function step(from, to) {
    if (!from.length) return;
    to.push(currentCopy());
    const prev = from.pop();
    recipe = prev.recipe;
    version = prev.version;
    source = prev.focus;
    changed();
  }
  click('undoMix', () => step(undo, redo));
  click('redoMix', () => step(redo, undo));
  function add(row) {
    if (recipe.layers.length >= 32) throw Error('每次最多 32 个图层');
    edit(() => {
      recipe.layers.push(row);
      source = recipe.layers.length - 1;
      if (!recipe.groups || (row.at + row.length > recipe.duration && row.group == null)) recipe.duration = 0;
    });
  }
  click('addLayer', () => {
    modal(
      '添加图层',
      `<button class="modalLine" id="pickSource">${icon('library')}从项目素材库添加</button>
  ${item.sources.length ? '<p class="sub">成品原料</p>' : ''}
  ${item.sources
    .filter((r) => !r.missing)
    .map((r) => `<button class="modalLine" data-add="${r.id}">${icon('plus')}${esc(r.title)}</button>`)
    .join('')}
  <p class="sub">合成音色</p>${Object.entries(names)
    .map(([k, v]) => `<button class="modalLine" data-instrument="${k}">${icon('wave')}${v}</button>`)
    .join('')}`
    );
    async function addItem(asset) {
      await cache([{ id: asset }]);
      add(sample(lib.get(asset)));
      panel.close();
    }
    click('pickSource', () => assetPicker(project, (it) => addItem(it.id)));
    each(body, '[data-add]', (b) => addItem(b.dataset.add));
    each(body, '[data-instrument]', (b) => {
      const kind = b.dataset.instrument;
      add({
        kind,
        at: 0,
        length: Math.min(duration(), 0.35),
        pan: 0,
        gain_db: -14,
        fade_in: 0,
        fade_out: 10,
        ...(kind === 'air'
          ? { low: 300, high: 6500, seed: 17, tilt: 1 }
          : {
              freq: kind === 'line' ? 240 : 120,
              drop: 0.18,
              ...(kind === 'line' ? { decay: 0.065, damping: 0.15 } : { half: 0.042, edge: 0.25 }),
            }),
      });
      panel.close();
    });
  });
  function timeline() {
    const end = duration();
    $('mixEnd').textContent = '/ ' + fmt(end) + ' s';
    $('nlayers').textContent = recipe.layers.length;
    $('undoMix').disabled = !undo.length;
    $('redoMix').disabled = !redo.length;
    const solo = recipe.layers.some((r) => r.solo && !r.mute);
    $('tracks').innerHTML =
      `<div class="mixRow ruler"><span>开始与时长 · 秒</span><div id="scale">${Array.from({ length: 6 }, (_, i) => `<span>${fmt((end * i) / 5, end < 1 ? 3 : 2)}</span>`).join('')}</div><div></div></div>` +
      recipe.layers
        .map((r, i) => {
          const it = lib.get(r.id);
          const wave = it
            ? peaksSVG(
                it.peaks,
                'currentColor',
                r.start / it.duration,
                (r.start + r.length * r.speed) / it.duration
              )
            : peaksSVG(
                Array.from({ length: 110 }, (_, k) =>
                  r.kind === 'air'
                    ? Math.sin((k / 110) * Math.PI) ** 2 * (0.4 + 0.5 * Math.abs(Math.cos(k * 2.21)))
                    : Math.exp(-k / 30) * (0.7 + 0.25 * Math.cos(k * 1.41))
                )
              );
          return `<div class="mixRow layerRow ${source === i ? 'focused' : ''} ${r.mute || (solo && !r.solo) ? 'silent' : ''}" style="--tint:${colors[i % colors.length]}">
      <button data-focus="${i}" class="layerLabel"><em>${String(i + 1).padStart(2, '0')}</em><span><b title="${esc(title(r))}">${esc(title(r))}</b><small>${fmt(r.gain_db, 1)} dB · ${r.id ? (r.group != null ? '移动声像' : r.wrap ? '循环纹理' : r.match ? '短窗匹配' : '采样') : '合成'}</small></span></button>
      <div class="lane"><button class="region" title="拖动调整图层位置" data-shift="${i}" style="left:${(r.at / end) * 100}%;width:${(Math.min(r.length, end - r.at) / end) * 100}%">${wave}</button></div>
      <div class="ms"><button data-mute="${i}" title="静音" class="${r.mute ? 'on' : ''}">M</button><button data-solo-layer="${i}" title="独听" class="${r.solo ? 'on' : ''}">S</button></div>
      </div>`;
        })
        .join('') +
      '<div class="headLine"><div id="cursor"></div></div>';
    each(view, '[data-focus]', (b, i) => {
      source = i;
      timeline();
      layerPanel();
    });
    each(view, '[data-mute]', (b, i) => edit(() => (recipe.layers[i].mute = !recipe.layers[i].mute)));
    each(view, '[data-solo-layer]', (b, i) => edit(() => (recipe.layers[i].solo = !recipe.layers[i].solo)));
    view.querySelectorAll('[data-shift]').forEach((b, i) => {
      b.onpointerdown = (e) => {
        if (e.button !== 0) return;
        const start = e.clientX,
          at = recipe.layers[i].at,
          w = b.parentElement.clientWidth;
        b.setPointerCapture(e.pointerId);
        const row = recipe.layers[i],
          g = recipe.groups?.[row.group];
        const first = g?.at || 0,
          last = Math.max(first, Math.min(end - row.length, g ? first + g.duration - 0.001 : end));
        let next = at;
        b.onpointermove = (ev) => {
          next = clamp(Math.round((at + ((ev.clientX - start) * end) / w) * 1000) / 1000, first, last);
          b.style.left = (next / end) * 100 + '%';
        };
        b.onpointerup = () => {
          source = i;
          if (at !== next) edit(() => (recipe.layers[i].at = next));
          else {
            timeline();
            layerPanel();
          }
        };
        b.onpointercancel = timeline;
      };
      b.onkeydown = (e) => {
        if (e.key === 'Enter') {
          source = i;
          timeline();
          layerPanel();
        }
      };
    });
    $('scale').onclick = safe(async (e) => {
      const box = $('scale').getBoundingClientRect();
      const t = ((e.clientX - box.left) / box.width) * end;
      stop();
      await play(t);
    });
    syncPlayer();
  }
  function layerPanel() {
    const r = recipe.layers[source];
    const fields = [];
    const field = (k, label, lo, hi, precision = 0.001) => fields.push([k, label, lo, hi, precision]);
    field('at', '时间轴起点 · s', 0, 120);
    field('length', '时长 · s', 0.00001, 120);
    if (r.id) {
      field('start', '原声起点 · s', 0, lib.get(r.id).duration);
      field('speed', '速度 · ×', 0.1, 5);
    }
    field('gain_db', '增益 · dB', -96, 24, 0.1);
    field('pan', '声像 · 左− 右+', -1, 1, 0.01);
    field('fade_in', '淡入 · ms', 0, 120000, 0.1);
    field('fade_out', '淡出 · ms', 0, 120000, 0.1);
    if (r.kind === 'sample' || r.kind === 'air') {
      field('low', '低切 · Hz', 0, 22000, 1);
      field('high', '高切 · Hz', 0, 96000, 1);
    }
    const regular = r.kind === 'sample' && r.group == null && !r.wrap;
    if (r.group != null) {
      field('pan_end', '末尾声像', -1, 1, 0.01);
      field('width', '立体声宽度', 0, 3, 0.01);
    }
    if (r.wrap) {
      field('wrap', '循环交叉 · s', 0.002, Math.min(5, r.length));
      field('phase', '循环相位', 0, 1);
    }
    if (r.match) field('window_ms', '匹配窗口 · ms', 1, 100, 0.1);
    if (regular) field('slope', '速度变化 / 秒', -25, 25, 0.01);
    if (r.kind === 'air') {
      field('seed', '种子', 0, 4294967295, 1);
      field('tilt', '包络倾斜', 0.01, 20);
    }
    if (r.kind === 'line' || r.kind === 'body') {
      field('freq', '基频 · Hz', 10, 10000, 1);
      field('drop', '滑音幅度', -1, 20);
    }
    if (r.kind === 'line') {
      field('damping', '阻尼', 0, 10);
      field('decay', '衰减 · s', 0.0001, 20);
    }
    if (r.kind === 'body') {
      field('half', '半衰期 · s', 0.0001, 15);
      field('edge', '泛音', 0, 5);
    }
    const fid = (k) => (k === 'gain_db' ? 'layerGain' : 'p_' + k);
    $('layerPanel').innerHTML =
      `<div class="hrow"><span class="swatch" style="background:${colors[source % 6]}"></span>
   <h2 class="shrink">${esc(title(r))}</h2><div class="spacer"></div>
   <button class="plain small" id="copyLayer">${icon('copy')}复制</button>
   <button class="plain small" id="removeLayer" ${recipe.layers.length === 1 ? 'disabled' : ''}>移除</button></div>
   <div class="paramGrid">${fields.map(([key, label, a, b, step]) => numberField(fid(key), label, +fmt(r[key] ?? (key === 'window_ms' ? 12 : 0), 6), a, b, step)).join('')}</div>
   ${r.id ? `<div class="hrow statusLine"><a href="${esc(libraryURL(r.id))}">${icon('wave')}原声 · ${fmt(lib.get(r.id).duration)} s</a><span class="spacer"></span>${regular ? `<label class="checkrow"><input type="checkbox" id="shortMatch" ${r.match ? 'checked' : ''}>短窗电平匹配</label>` : r.wrap ? '循环纹理' : `子混音 ${r.group + 1} · ${fmt(recipe.groups[r.group].duration)} s`}</div>` : '<p class="sub">图形表示合成包络，实际声音以试听为准。</p>'}`;
    fields.forEach(([key]) => {
      const el = $(fid(key));
      el.onchange = safe(() => {
        let n;
        try {
          n = val(el.id);
        } catch (e) {
          el.value = r[key] || 0;
          throw e;
        }
        edit(() => {
          r[key] = n;
          if (r.group == null && ['at', 'length'].includes(key) && r.at + r.length > recipe.duration)
            recipe.duration = 0;
        }, false);
      });
    });
    if (regular)
      $('shortMatch').onchange = () =>
        edit(() => {
          r.match = !r.match;
          if (r.match) {
            r.low = r.low || 40;
            r.high = r.high || 15000;
          }
        });
    click('copyLayer', () => add({ ...r }));
    click('removeLayer', () =>
      edit(() => {
        recipe.layers.splice(source, 1);
        source = Math.min(source, recipe.layers.length - 1);
      })
    );
    $('busBar').innerHTML =
      numberField('masterGain', '总增益 · dB', recipe.gain_db, -48, 24, 0.1) +
      numberField('mixDuration', '总长 · 0 自动', recipe.duration, 0, 120) +
      `<label class="checkrow"><input type="checkbox" id="normMix" ${recipe.normalize ? 'checked' : ''}>归一化</label>
    <div class="spacer"></div><span class="sub">${recipe.rate / 1000} kHz · ${recipe.channels === 1 ? '单声道' : '立体声'}</span>
    ${recipe.bus ? '<button class="soft small" id="busEdit">拟音母线</button>' : ''}`;
    for (const [k, n] of [
      ['masterGain', 'gain_db'],
      ['mixDuration', 'duration'],
    ])
      $(k).onchange = safe(() => {
        const next = val(k);
        edit(() => (recipe[n] = next), false);
      });
    $('normMix').onchange = () => edit(() => (recipe.normalize = !recipe.normalize));
    if (recipe.bus)
      click('busEdit', () => {
        const x = recipe.bus;
        modal(
          '拟音母线',
          `<p class="sub">匹配短声能量并保留 ${x.room.length} 个早期反射。单层独听也会经过母线。</p>
     <div class="paramGrid">${numberField('drive', '饱和度', x.drive, 0.001, 20)}${numberField('energy', '目标能量', x.energy, 0.000001, 1e6)}${numberField('playDb', '回放补偿 · dB', x.play_db, -96, 24, 0.1)}</div>
     <div class="hrow"><button id="dryOnly" class="soft">移除母线</button><button id="applyBus" class="primary">应用</button></div>`
        );
        click('dryOnly', () => {
          edit(() => delete recipe.bus);
          panel.close();
        });
        click('applyBus', () => {
          const v = { drive: val('drive'), energy: val('energy'), play_db: val('playDb') };
          edit(() => Object.assign(x, v));
          panel.close();
        });
      });
  }

  function versions() {
    const note = $('mixNote')?.value || '';
    const badge = { approved: '已批准', draft: '待审核', rejected: '已退回' };
    const saved = db.versions.find((r) => r.version === version);
    const row = (
      v,
      label,
      help,
      extra
    ) => `<button class="vLine ${version === v ? 'active' : ''}" data-v="${v}" data-chosen="${db.selected === v ? 'yes' : 'no'}">
    <span><b>${esc(label)}</b>${db.selected === v ? '<em>当前选用</em>' : extra || ''}</span>
    <small>${esc(help)}</small>
   </button>`;
    $('versions').innerHTML =
      `<div class="hrow"><h2>版本记录 <span class="badge">${db.versions.length}</span></h2><span class="spacer"></span>
   <span class="sub">基于 ${versionName(version)}</span></div>
   <div class="versionSet">
   ${row('', db.base ? '原件 · 可编辑配方' : '原件', fmt(item.duration) + ' s · ' + fmt(item.peak_db, 1) + ' dBFS')}
   ${db.versions.map((r) => row(r.version, 'V' + r.number + '  ' + (r.note || '未命名'), when(r.created) + ' · ' + r.layers + ' 层 · ' + fmt(r.peak_db, 1) + ' dBFS', '<small>' + badge[r.status] + '</small>')).join('')}
   </div>
   <div class="saveWell">
   <label>${dirty ? '草稿已保存在本机浏览器' : '版本说明'}<input type="text" id="mixNote" maxlength="240" placeholder="例如，收短尾声，突出撞击" value="${esc(note)}"></label>
   <button id="saveVersion" class="primary">${icon('save')}保存新版本</button>
   <p class="sub">${recipe.layers.some((r) => r.solo && !r.mute) ? '独听已开启，保存时只输出独听图层。' : '保存后可试听、选用或退回。批量交付默认使用已选版本。'}</p></div>
   ${
     !dirty && (version || db.selected)
       ? `<div class="choice">
    <h3>${versionName(version)} · 选版</h3>
    <input type="text" placeholder="审核意见（可选）" maxlength="500" id="decisionNote">
    <div class="hrow"><button id="approveVersion" class="soft" ${version === db.selected ? 'disabled' : ''}>${icon('check')}${version ? '选为交付版' : '恢复原件'}</button>
     ${version ? '<button class="plain" id="rejectVersion">退回</button>' : ''}</div>
    ${saved ? `<a class="sub" download="${id}-v${saved.number}.wav" href="${esc(detail(version, true))}">下载此版 WAV</a>` : ''}
   </div>`
       : ''
   }
   ${
     db.decisions.length
       ? '<h3>审核记录</h3>' +
         db.decisions
           .slice()
           .reverse()
           .map(
             (r) =>
               `<p class="sub">${when(r.created)} · ${versionName(r.version)} ${r.status === 'rejected' ? '退回' : '选用'}<br>${esc(r.note)}</p>`
           )
           .join('')
       : ''
   }`;
    each($('versions'), '[data-v]', (b) => openVersion(b.dataset.v));
    $('mixNote').oninput = remember;
    click('saveVersion', () =>
      working('saveVersion', async () => {
        const start = change,
          rec = await api('mix', { ...context, parent: version, recipe, note: $('mixNote').value });
        db = await read();
        if (start === change) {
          $('mixNote').value = '';
          await openVersion(rec.version, true);
        } else versions();
        toast(
          '已保存 V' +
            rec.number +
            (rec.stats.reduction_db ? ' · 峰值保护降低 ' + fmt(rec.stats.reduction_db, 1) + ' dB' : '')
        );
      })
    );
    async function decide(status) {
      db = await api('mix/select', {
        ...context,
        version,
        status,
        note: $('decisionNote').value,
        expected: db.selected,
      });
      versions();
      toast('当前交付版本 · ' + versionName(db.selected));
    }
    if ($('approveVersion')) click('approveVersion', () => decide(version ? 'approved' : 'original'));
    if ($('rejectVersion')) click('rejectVersion', () => decide('rejected'));
  }
  function render() {
    timeline();
    layerPanel();
    versions();
  }
  async function openVersion(v, force = false) {
    if (dirty && !force && !confirm('放弃当前未保存的草稿并打开所选版本？')) return;
    const token = ++change;
    const fresh = v ? (await read(v)).recipe : base();
    await cache(fresh.layers);
    if (token !== change) return;
    stop();
    version = v;
    recipe = fresh;
    dirty = false;
    source = 0;
    undo = [];
    redo = [];
    remember();
    render();
  }
  document.addEventListener(
    'keydown',
    safe(async (e) => {
      if (!keyReady(e)) return;
      if (e.code === 'Space') {
        e.preventDefault();
        await toggle();
      }
      if (e.key.toLowerCase() === 'a') await compare('base');
      if (e.key.toLowerCase() === 'b') await compare('mix');
    })
  );
  const old = localValue(draft, null);
  if (old && (!old.version || db.versions.some((r) => r.version === old.version))) {
    version = old.version;
    recipe = old.recipe;
    source = old.focus;
    dirty = true;
    await cache(recipe.layers);
    render();
    $('mixNote').value = old.note || '';
  } else await openVersion(db.selected, true);
}
