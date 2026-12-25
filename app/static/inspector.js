'use strict';

function mark(type) {
  return `<span class="mark ${esc(type)}">${esc(kinds[type] || '音频')}</span>`;
}

function drawDetails() {
  const it = current;
  $('title').textContent = it?.title || '未选择素材';
  $('title').title = it?.title || '';
  $('info').textContent = it
    ? [
        it.duration.toFixed(3) + ' s',
        it.sample_rate / 1000 + ' kHz',
        it.channels === 2 ? '立体声' : '单声道',
        '峰值 ' + it.peak_db.toFixed(1) + ' dBFS',
      ].join('   ·   ')
    : '导入 WAV 或选择已有声音';
  $('trail').textContent = it
    ? [proj(it.view_project), it.collection].filter(Boolean).join('  /  ')
    : '素材详情';
  $('kindBadge').innerHTML = it ? mark(it.type) : '';
  $('openMusic').hidden = !!it?.speech || (it?.type !== 'music' && !(it?.duration > 120));
  $('openMix').hidden = !$('openMusic').hidden || (!!it?.speech && it.duration > 120);
  $('previousAsset').hidden = !returning.length;
  $('total').textContent = clock(it?.duration || 0);
  $('fav').classList.toggle('on', !!it?.favorite);
  $('noAudio').hidden = !!it;
  $('record').hidden = !it;
  document.querySelectorAll('.editor button,.editor input').forEach((b) => (b.disabled = !it));
  $('reuse').hidden = !it?.prompt;
  $('reuse').querySelector('span').textContent = it?.speech ? '配音台' : '复用参数';
  $('reuse').title = it?.speech ? '在配音台复用音色和原文' : '复用提示词和参数';
  $('reuse').setAttribute('aria-label', $('reuse').title);
  $('openMix').querySelector('span').textContent = it?.selected
    ? '已选版'
    : it?.mix_count
      ? '版本 · ' + it.mix_count
      : it?.layered
        ? '分层编辑'
        : '合成台';
  $('openMix').classList.toggle('hasRecipe', !!(it?.selected || it?.layered));
  $('eventCount').textContent = it?.events?.length || '';
}

function relationList(items, title) {
  if (!items.length) return '';
  const gameCount = items.filter((r) => r.type === 'game').length;
  return `<div class="sectionHead"><h3>${title} <span class="badge">${items.length}</span></h3>
  ${gameCount ? `<span class="hint">其中 ${gameCount} 个游戏成品</span>` : ''}</div>
  <div class="relations">${items
    .map(
      (r) => `<div class="relation">
   <button class="solo" title="试听原声 · ${esc(r.title)}" data-solo="${esc(r.id)}" ${r.missing ? 'disabled' : ''}>${icon('play')}</button>
   <button class="visit" data-link="${esc(r.id)}" ${r.missing ? 'disabled' : ''}>
    <span class="labels"><b>${esc(r.title)}</b><small>${esc(r.prompt || proj(r.project))}</small></span>
    ${r.seed == null ? mark(r.type) : `<span class="seed">#${esc(r.seed)}</span>`}${icon('right')}
   </button></div>`
    )
    .join('')}</div>`;
}

function rowValue(label, value, code = false) {
  if (value === undefined || value === null || value === '') return '';
  return `<div class="property"><dt>${esc(label)}</dt><dd class="${code ? 'mono' : ''}">${esc(value)}</dd></div>`;
}

function production(it) {
  let content = '';
  if (it.prompt) {
    content += `<div class="sectionHead"><h3>${it.speech ? '配音原文' : '生成提示词'}</h3><div class="spacer"></div>${it.prompt_count > 1 ? `<button id="samePair" class="plain small">同提示词 · ${it.prompt_count} 条 ${icon('right')}</button>` : ''}
   ${it.batch ? `<button id="sameBatch" class="plain small">查看同批次 ${icon('right')}</button>` : ''}</div>
   <div class="prompts"><p>${esc(it.prompt)}</p>
   ${it.caption ? `<div class="hint">${it.speech ? '实际读法' : '实际模型输入'}</div><p lang="${it.speech ? 'zh-CN' : 'en'}">${esc(it.caption)}</p>` : ''}</div>
   <div class="params"><span>种子 <b>${esc(it.seed ?? '未记录')}</b></span>
    ${it.steps ? `<span>${esc(it.steps)} 步</span>` : ''}
    ${it.variant ? `<span>变体 ${esc(it.variant)}</span>` : ''}
    ${it.model ? `<span>${esc(it.model)}</span>` : ''}
    ${it.task === 'music' ? `<span>目标 · ${esc(it.music?.meter || '自由')} ${it.music?.bpm ? esc(it.music.bpm) + ' BPM' : ''}</span>` : ''}
   </div>`;
    if (it.speech) {
      const s = it.speech,
        p = s.profile;
      content += `<dl>${rowValue('音色版本', p.name + ' · v' + p.version + ' · ' + (p.reference?.label || p.speaker))}${rowValue('用途', s.scene)}
      ${p.reference ? rowValue('固定声线', p.reference.sha256.slice(0, 12)) : rowValue('情绪与语速', s.emotion + ' · ' + s.pace)}${rowValue('分段', s.segments.length + ' 段' + (s.beats ? ' · 分句表演' : s.segments.length > 1 ? ' · 段间 ' + s.pause_ms + ' ms' : ''))}
      ${(s.beats || []).map((b, i) => rowValue('第 ' + (i + 1) + ' 段', b.text + ' · ' + directionLabel(b)) + (b.performance ? rowValue('表演样声 ID', b.performance.id, true) : '')).join('')}
      ${s.screening ? rowValue('智能候选', '第 ' + (s.screening.index + 1) + ' 版') : ''}
      ${s.performance ? rowValue('情绪表演', directionLabel(s)) + rowValue('表演样声 ID', s.performance.id, true) : ''}
      ${s.pronunciation ? rowValue('本句读音', s.pronunciation) : ''}
      ${s.instruct ? rowValue('表演指令', s.instruct) : ''}${it.voice_batch ? rowValue('台词编号', it.voice_batch.line_id) : ''}</dl>
      ${it.voice_batch ? `<a class="soft small" href="/voice?${esc(new URLSearchParams({ project: it.project, batch: it.voice_batch.id }))}">${icon('layers')}打开批量选版</a>` : ''}`;
    }
  } else if (!it.sources.length) {
    content += `<h3>来源</h3><p class="paragraph">${esc(it.type === 'baseline' ? '基准录音，未使用生成提示词。' : '导入的 WAV 暂无原料关联。')}</p>`;
  }
  content += relationList(it.sources, '使用的原料') + relationList(it.outputs, '引用这条声音的成品与候选');
  if (it.mix_uses?.length) content += relationList(it.mix_uses, '引用这条原声的合成');
  if (it.refs?.length)
    content += `<h3>制作记录与配方</h3><div class="paths">${it.refs
      .map((r, n) =>
        it.archived_refs.includes(n)
          ? `<button class="plain evidence mono" data-proof="${n}"><span>${esc(r)}</span> ${icon('right')}</button>`
          : `<div class="mono">${esc(r)}</div>`
      )
      .join('')}</div>`;
  if (it.target) content += `<h3>游戏文件</h3><div class="paths mono">${esc(it.target)}</div>`;
  if (it.notes) content += `<h3>备注</h3><p class="paragraph">${esc(it.notes)}</p>`;
  return content;
}

function eventsPanel(it) {
  const events = it.events || [],
    beds = it.beds || [];
  return `<dl>${rowValue('所在项目', proj(it.view_project))}
  ${rowValue(
    '关联项目',
    [it.project, ...it.projects]
      .filter((p) => p !== it.view_project)
      .map(proj)
      .join('、')
  )}
  ${rowValue('目标文件', it.target, true)}${rowValue('角色', it.role)}${rowValue('动作', it.action)}
  ${rowValue('授权记录', it.rights || '待核实')}</dl>
  <div class="sectionHead"><h3>复听定位 <span class="badge">${events.length}</span></h3>
  ${events.length ? '<span class="hint">选择时间点查看同时触发的声音</span>' : ''}</div>
  <div class="eventList">${events
    .map(
      (e, index) => `<button class="event" data-event="${index}">
   <span class="seed">${e.time.toFixed(3)} s</span>
   <span class="labels"><b>${esc([e.clip, state.clips[e.clip]].filter(Boolean).join(' · '))}</b>
   <small>${esc(e.cue)}${e.frame === undefined ? '' : ' · 第 ' + esc(e.frame) + ' 帧'}</small></span>${icon('right')}
  </button>`
    )
    .join('')}</div>
  ${beds.length ? `<h3>持续环境声</h3>${beds.map((clip) => `<button class="soft bed" data-bed="${esc(clip)}">${esc(clip)}</button>`).join('')}` : ''}
  ${!events.length && !beds.length ? '<p class="hint">当前项目尚未登记此音频的实录事件。</p>' : ''}`;
}

function notesPanel(it) {
  const field = (id, label, val, limit = 80, params = '') =>
    `<label>${label}<input id="${id}" type="text" maxlength="${limit}" ${params} value="${esc(val)}"></label>`;
  return `<div class="sectionHead"><h3>${esc(proj(it.view_project))}</h3><button class="plain small" id="linkProject">管理关联项目 ${icon('right')}</button></div>
 <div class="editFields">
  ${field('groupName', '分组', it.collection, 80, 'list="groupNames"')}
  ${field('tags', '标签，用逗号分隔', (it.tags || []).join('，'), 3200)}
  ${field('role', '角色', it.role)}
  ${field('action', '动作', it.action)}
  ${field('target', '目标文件', it.target, 2048, 'placeholder="仅登记路径，不写入游戏"')}
  ${field('rights', '授权记录', it.rights, 2048, 'placeholder="来源和使用范围，留空为待核实"')}
  <label class="span">项目备注<textarea rows="2" id="notes" maxlength="2048">${esc(it.notes)}</textarea></label>
 </div><div class="noteFoot"><small class="hint">仅更新这个项目内的标注</small>
  <button class="primary" id="saveNote">保存标注</button></div>`;
}

function filePanel(it) {
  return `<div class="sectionHead"><h3>原始 WAV</h3><button class="plain small" id="findFile">${icon('folder')} 在访达中显示</button></div>
  <dl>${rowValue('素材 ID', it.id, true)}${rowValue('原件路径', it.path, true)}${rowValue('SHA-256', it.sha256, true)}
   ${rowValue('创建时间', new Date(it.created).toLocaleString('zh-CN'))}${rowValue('来源', kinds[it.type])}
   ${rowValue('主项目', proj(it.project))}${rowValue('关联项目', it.projects.join('、'))}
   ${rowValue('模型', it.model, true)}${rowValue('权重修订', it.revision, true)}${rowValue('权重 SHA-256', it.weights_sha256, true)}${rowValue('MLX Audio', it.mlx_audio)}
   ${rowValue('推理设备', it.device)}${rowValue('生成耗时', it.elapsed_s ? it.elapsed_s + ' 秒' : '')}
   ${rowValue('批次', it.batch, true)}${rowValue('授权记录', it.rights || '待核实')}</dl>`;
}

const panes = { source: production, event: eventsPanel, note: notesPanel, file: filePanel };
function inspect(name = tab) {
  if (!current) return;
  tab = name;
  const it = current,
    el = $('inspector');
  for (const key of Object.keys(panes)) $(key + 'Tab').classList.toggle('active', tab === key);
  el.innerHTML = panes[tab](it);
  el.scrollTop = 0;
  if ($('samePair')) click('samePair', () => filterBy('prompt_id', it.prompt_id));
  el.querySelectorAll('[data-proof]').forEach(
    (b) =>
      (b.onclick = safe(async () => {
        const evidence = await api('items/' + it.id + '/evidence/' + b.dataset.proof);
        modal(
          '制作记录 · 只读',
          `<p class="mono">${esc(evidence.name)}</p><div class="text mono" id="recipe"></div><p class="mono">SHA-256 · ${esc(evidence.sha256)}</p>`
        );
        const doc = $('recipe');
        const stem = it.target
          ?.split('/')
          .at(-1)
          ?.replace(/\.wav$/i, '');
        const needle = [it.id, it.sha256, it.target, stem, it.title].find(
          (key) => key && evidence.text.includes(key)
        );
        if (!needle) {
          doc.textContent = evidence.text;
          return;
        }
        const where = evidence.text.indexOf(needle);
        const mark = document.createElement('mark');
        mark.textContent = needle;
        doc.append(evidence.text.slice(0, where), mark, evidence.text.slice(where + needle.length));
        doc.scrollTop =
          mark.getBoundingClientRect().top - doc.getBoundingClientRect().top - doc.clientHeight * 0.62;
      }))
  );
  if ($('sameBatch')) click('sameBatch', () => filterBy('batch', it.batch));
  if ($('findFile')) click('findFile', () => api('reveal', { item: it.id }));
  if ($('linkProject')) click('linkProject', () => edit(it));
  el.querySelectorAll('[data-solo]').forEach((b) => (b.onclick = () => solo(b)));
  el.querySelectorAll('[data-link]').forEach(
    (b) =>
      (b.onclick = safe(async () => {
        returning.push({ ...currentRef(it), tab, scroll: el.scrollTop });
        await choose(b.dataset.link, undefined, { keepStack: true });
      }))
  );
  el.querySelectorAll('[data-event]').forEach(
    (b) =>
      (b.onclick = safe(() => {
        const event = it.events[+b.dataset.event];
        return goToCue(event.clip, event.time, it);
      }))
  );
  el.querySelectorAll('[data-bed]').forEach((b) => (b.onclick = safe(() => goToCue(b.dataset.bed, '', it))));
  if ($('saveNote'))
    click('saveNote', async () => {
      const data = {
        collection: $('groupName').value,
        tags: $('tags')
          .value.split(/[，,]/)
          .map((s) => s.trim())
          .filter(Boolean),
      };
      for (const k of ['action', 'role', 'target', 'notes', 'rights']) data[k] = $(k).value;
      const saved = await api('annotate', { id: it.id, project: it.view_project, data });
      Object.assign(it, saved);
      if (current === it) drawDetails();
      await refresh(true);
      toast('标注已保存到 ' + proj(it.view_project));
    });
}

for (const key of Object.keys(panes)) click(key + 'Tab', () => inspect(key));
click('previousAsset', async () => {
  const ref = returning.pop();
  if (!ref) return;
  await choose(ref.id, ref.view_project, { keepStack: true, pane: ref.tab });
  $('inspector').scrollTop = ref.scroll;
});

async function choose(id, project, options = {}) {
  const token = ++choosing;
  stop();
  if (!options.keepStack) returning = [];
  if (!id) {
    current = null;
    selected = null;
    drawDetails();
    $('clock').textContent = clock(0);
    highlight();
    return false;
  }
  const url =
    'items/' + encodeURIComponent(id) + (project == null ? '' : '?' + new URLSearchParams({ project }));
  const item = await api(url);
  if (token !== choosing) return false;
  selected = id;
  current = item;
  if (item.duration > 15)
    api('peaks/' + id + '?bins=4096')
      .then((row) => {
        if (current === item) {
          item.peaks = row.peaks;
          draw();
        }
      })
      .catch(report);
  localStorage.setItem(storageKey('selected'), id);
  let draft = {};
  try {
    draft = JSON.parse(localStorage.getItem(draftKey(item)) || '{}');
  } catch {}
  cfg = { ...defaults(item), ...item.edit, ...draft };
  cursor = cfg.start;
  drawDetails();
  sync(false);
  inspect(options.pane || 'source');
  highlight();
  if (options.mobile && matchMedia('(max-width:850px)').matches)
    document.querySelector('.workspace').scrollIntoView({ block: 'start' });
  return true;
}
