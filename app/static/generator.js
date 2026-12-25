'use strict';
const soundPresets = [
  [
    '挥刀',
    'sword',
    '沉重的长刀快速挥过，近距离破风声，干净利落，无音乐。',
    'One powerful swing of a heavy steel blade, a fast close-up rush of air. Isolated dry foley, quiet background, no music.',
    2,
  ],
  [
    '火焰',
    'fire',
    '火焰突然燃起，低沉的呼啸后有细碎的火星爆裂声。',
    'A sudden burst of fire igniting with a deep fiery whoosh and short crackling embers, isolated sound effect, clean recording.',
    3,
  ],
  [
    '雨声',
    'rain',
    '安静的树林里，雨点落在树叶上，远处偶尔有鸟叫。',
    'Light rain falling on leaves in a quiet forest, a few birds singing far in the distance, soft detailed stereo field recording.',
    8,
  ],
  [
    '金属',
    'sword',
    '两把剑碰撞一次，发出短促而清脆的金属颤音。',
    'Two heavy steel swords clash once with a crisp metallic bite followed by a short bright ring. Clean close foley.',
    2,
  ],
  [
    '脚步',
    'wave',
    '厚皮靴踩过铺满落叶的小路，脚步均匀，近距离录音。',
    'Steady footsteps wearing heavy leather boots crunching through dry leaves on a dirt path, close mic recording.',
    5,
  ],
  [
    '雷鸣',
    'rain',
    '远处一声低沉的雷鸣，在山谷里回荡，逐渐消散。',
    'A deep thunderclap far away in a mountain valley rolling into a slow fading rumble, natural outdoor ambience.',
    6,
  ],
  [
    '界面确认',
    'star',
    '游戏菜单确认，轻快的两声清脆玻璃音，短促无杂音。',
    'A short video game menu confirmation, two delicate ascending glass chimes, clean isolated UI audio.',
    1.5,
  ],
  [
    '魔法',
    'magic',
    '水晶魔法凝聚后绽放，清亮的泛音缓缓消散。',
    'A magical crystal power-up building to a sparkling release, shimmering glassy overtones fading gently. Isolated fantasy sound effect.',
    4,
  ],
  [
    '大风',
    'wind',
    '风吹过松林，树枝轻轻摇晃，环境音自然起伏。',
    'A broad wind gust blowing through a pine forest, branches rustling softly, immersive natural stereo ambience.',
    8,
  ],
];
function range(el) {
  el.style.setProperty('--pct', (100 * (+el.value - el.min)) / (el.max - el.min) + '%');
}

const musicPresets = [
  [
    '探索',
    'music',
    '薄雾中的古道，古琴、竹笛和稀疏的弦乐，给环境声和战斗留出空间。',
    'Misty mountain pass at dawn. Sparse plucked guqin ostinato, warm chamber strings, restrained bamboo flute and soft low drums. Clear game score with room for action.',
    96,
    80,
    'loop',
    '4/4',
  ],
  [
    '交锋',
    'fire',
    '两军交锋，低弦与鼓点交替推进，紧张克制，避免盖过刀剑声。',
    'Tense tactical battle score. Deep skin drums answer a short low string ostinato. Restrained brass and measured accents leave space for combat effects.',
    48,
    120,
    'loop',
    '4/4',
  ],
  [
    '主题',
    'star',
    '风雪初霁，箫声引出主旋律，逐渐加入弦乐和定音鼓，最终平静收束。',
    'Historical adventure title theme. A solitary bamboo flute introduces a memorable motif, gradually joined by cello, warm orchestral strings and distant timpani, resolving softly.',
    90,
    72,
    'theme',
    '4/4',
  ],
  [
    '夜营',
    'wave',
    '夜色中的营地，悠长泛音、安静的低音弦乐和远处零星的钟声。',
    'Quiet night camp. Evolving harmonics with low bowed strings, sparse distant bells and a soft open stereo field.',
    60,
    '',
    'ambient',
    'free',
  ],
  [
    '小镇',
    'music',
    '午后的市集，轻盈的木管、小提琴拨弦与手鼓。',
    'Afternoon town market. Playful clarinet, pizzicato strings and a subtle hand drum in a light waltz.',
    48,
    90,
    'loop',
    '3/4',
  ],
  [
    '星海',
    'magic',
    '遥远星系中缓慢漂移的合成器和细碎的玻璃音色。',
    'Slowly drifting analog synths, glass harmonics and a quiet pulsing bass in the far reaches of space.',
    60,
    64,
    'ambient',
    '4/4',
  ],
];
let taskType = 'sfx',
  inventory = null,
  retryInventory = null,
  invReq = 0,
  submitting = false;
const draftByTask = new Map();
const isMusic = () => taskType === 'music';
const chosenModel = () => inventory?.models.find((v) => v.id === $('chooseModel').value);
const modelName = (v) => v?.name.replace('Stable Audio 3 ', '') || '未配置';
const canCreate = () => !!chosenModel()?.available && inventory?.project === $('dest').value && !submitting;
function setLength(t) {
  const box = $('duration');
  box.value = clamp(+t, +box.min, +box.max);
  $('length').value = box.value;
  range($('length'));
}
function drawModel() {
  const m = chosenModel(),
    length = $('duration').value;
  const min = isMusic() ? 4 : 0.3,
    max = m?.limits[taskType] || (isMusic() ? 380 : 60);
  for (const k of ['length', 'duration']) {
    $(k).min = min;
    $(k).max = max;
  }
  $('durationMin').textContent = min + ' s';
  $('durationMax').textContent = max + ' s';
  setLength(length);
  $('create').disabled = !canCreate();
  $('credit').hidden = !m?.available;
  const pinned = m && inventory.preferences[taskType] === m.id;
  $('pinModel').textContent = pinned ? '取消默认' : '设为默认';
  $('pinModel').disabled = !pinned && !m?.available;
  const available = inventory
    ? [...inventory.models, inventory.speech, inventory.design, inventory.clone].filter((r) => r?.available)
    : [];
  const ready = available.length;
  $('model').textContent = retryInventory ? '等待重试' : ready ? '本地模型 ' + ready : '素材模式';
  $('engine').classList.toggle('muted', !ready);
  $('engine').title =
    '模型管理 · ' + (ready ? available.map((r) => r.name).join(' · ') : m?.reason || '读取中');
  $('modelReason').textContent = retryInventory
    ? '读取本地模型失败，稍后自动重试。仍可导入和编辑 WAV。'
    : !m?.available
      ? (m?.reason || '模型不可用') + '，仍可导入和编辑 WAV。'
      : '';
  $('modelReason').hidden = !!m?.available;
  $('chooseModel').title = m ? m.name + ' · ' + (m.revision || '无来源修订') : '';
}
function modelOptions(prefer) {
  const rows = inventory?.models.filter((m) => m.tasks.includes(taskType)) || [];
  const base = inventory?.defaults[taskType];
  $('chooseModel').innerHTML = rows
    .map(
      (m) =>
        `<option value="${esc(m.id)}" ${!m.available ? 'disabled' : ''}>${esc(modelName(m))}${!m.available ? ' · 未就绪' : m.id === base ? ' · 默认' : ''}</option>`
    )
    .join('');
  $('chooseModel').value = rows.some((m) => m.id === prefer) ? prefer : base || '';
  drawModel();
}
async function loadModels(prefer, verify = false) {
  const project = $('dest').value,
    task = taskType;
  if (!prefer && retryInventory?.project === project && retryInventory.task === task)
    prefer = retryInventory.prefer;
  if (!prefer && inventory?.project === project) prefer = $('chooseModel').value;
  const token = ++invReq;
  if (inventory?.project !== project) {
    $('create').disabled = true;
    $('pinModel').disabled = true;
  }
  let data;
  try {
    data = await api('models?' + new URLSearchParams({ project, verify: verify ? 1 : 0 }));
  } catch (error) {
    if (token !== invReq || project !== $('dest').value) return;
    if (verify) throw error;
    // Keep the library usable and retry this choice on the next poll.
    retryInventory = { project, task, prefer };
    inventory = null;
    modelOptions();
    return;
  }
  if (token !== invReq || project !== $('dest').value) return;
  retryInventory = null;
  inventory = data;
  modelOptions(prefer);
}
function showModels() {
  if (!inventory) return;
  modal(
    '本地模型',
    `<p class="hint">MLX 本机推理。模型需单独配置，切换不会下载文件。生成前请核对模型与素材许可。</p>` +
      [...inventory.models, inventory.speech, inventory.design, inventory.clone]
        .filter(Boolean)
        .map(
          (
            m
          ) => `<div class="modelEntry"><div class="labelLine"><b>${esc(m.name)}</b><span class="tag">${m.available ? '就绪' : '不可用'}</span></div>
 <small>${m.tasks.map((t) => (kinds[t] && t !== 'music' ? kinds[t] : t === 'music' ? '背景音乐 ≤ ' + m.limits[t] + ' s' : '音效 ≤ 60 s')).join('　·　')}${m.bytes ? '　·　' + (m.bytes / 1024 ** 3).toFixed(2) + ' GiB' : ''}</small>
 <p>${esc(m.reason || m.revision || '没有来源清单')}</p>
 ${m.weights_sha256 ? `<p>${m.verified ? '主权重与清单一致' : '主权重未提供对照值'} · SHA-256<br>${esc(m.weights_sha256)}</p>` : ''}</div>`
        )
        .join('') +
      '<button class="soft" id="manageModels">模型管理 · 下载与离线安装</button><div class="labelLine"><span class="hint">校验将读取所有本地权重。</span><button class="soft" id="verifyModels">校验文件</button></div>'
  );
  click('manageModels', openModelManager);
  click('verifyModels', async () => {
    const b = $('verifyModels');
    b.disabled = true;
    b.textContent = '正在核对…';
    try {
      await loadModels(null, true);
      if (panel.open && $('verifyModels') === b) showModels();
    } finally {
      b.disabled = false;
      b.textContent = '校验文件';
    }
  });
}
function openModelManager() {
  const query = new URLSearchParams();
  if (mode === 'create') {
    query.set('create', taskType);
    query.set('project', $('dest').value);
    if (chosenModel()) query.set('model', chosenModel().slug);
  } else {
    if (scope !== all) query.set('project', scope);
    if (current) query.set('item', current.id);
  }
  location.href = '/models?' + query;
}
click('engine', openModelManager);
click('modelsInfo', showModels);
$('dest').onchange = safe(() => loadModels());
$('chooseModel').onchange = () => {
  const t = +$('duration').value;
  drawModel();
  if (t > +$('duration').max) toast('已将时长调整到新模型上限 ' + $('duration').max + ' 秒');
};
click('pinModel', async () => {
  const project = $('dest').value,
    m = chosenModel(),
    task = taskType;
  if (!m || inventory.project !== project) return;
  const model = inventory.preferences[task] === m.id ? 'auto' : m.id;
  await api('models/default', { project, task, model });
  await loadModels(model === 'auto' ? 'auto' : m.id);
  toast(proj(project) + ' · ' + (model === 'auto' ? '恢复自动选择' : '已设为默认模型'));
});
function changeTask(next) {
  if (next !== taskType) {
    const previous = {};
    for (const k of [
      'prompt',
      'english',
      'duration',
      'seed',
      'steps',
      'genTitle',
      'generateCollection',
      'tempo',
      'meter',
      'structure',
    ])
      previous[k] = $(k).value;
    draftByTask.set(taskType, {
      previous,
      count,
      project: $('dest').value,
      model: $('chooseModel').value,
      hidden: $('englishBox').hidden,
    });
    taskType = next;
    const d = draftByTask.get(next);
    const data = d?.previous || {
      prompt: '',
      english: '',
      duration: isMusic() ? 60 : 3,
      seed: '',
      steps: 8,
      genTitle: '',
      generateCollection: $('collection').value,
      tempo: '',
      meter: '4/4',
      structure: 'loop',
    };
    for (const [k, v] of Object.entries(data)) $(k).value = v;
    $('englishBox').hidden = d?.hidden ?? true;
    $('promptHint').textContent = data.english ? '已配英文提示词' : '中文自动转英文';
    $('countText').textContent = data.prompt.length + ' / 1024';
    count = d?.count ?? (isMusic() ? 1 : 2);
    modelOptions(d?.project === $('dest').value ? d.model : null);
    setLength(data.duration);
  }
  $('taskSfx').classList.toggle('chosen', !isMusic());
  $('taskMusic').classList.toggle('chosen', isMusic());
  $('taskSfx').setAttribute('aria-pressed', !isMusic());
  $('taskMusic').setAttribute('aria-pressed', isMusic());
  $('composition').hidden = !isMusic();
  $('prompt').placeholder = isMusic() ? '描述场景、乐器、情绪与音乐走向…' : '描述想要的声音、环境和质感…';
  renderPresets();
  countButtons();
}
click('taskMusic', () => changeTask('music'));
click('taskSfx', () => changeTask('sfx'));
$('length').oninput = (e) => setLength(e.target.value);
$('duration').onchange = (e) => setLength(e.target.value || 3);
setLength(3);
function countButtons() {
  $('counts').innerHTML = [1, 2, 3, 4, 8]
    .map(
      (n) =>
        '<button class="' +
        (n === count ? 'chosen' : '') +
        '" aria-pressed="' +
        (n === count) +
        '">' +
        n +
        '</button>'
    )
    .join('');
  [...$('counts').children].forEach(
    (b) =>
      (b.onclick = () => {
        count = +b.textContent;
        countButtons();
      })
  );
  $('create').querySelector('span').textContent = '生成 ' + count + (isMusic() ? ' 段音乐' : ' 条音效');
}
countButtons();
click('random', () => {
  $('seed').value = crypto.getRandomValues(new Uint32Array(1))[0];
});
function onPrompt() {
  $('countText').textContent = $('prompt').value.length + ' / 1024';
  $('english').value = '';
  $('englishBox').hidden = true;
  $('promptHint').textContent = '中文自动转英文';
}
$('prompt').oninput = onPrompt;
function setPrompt(desc, cap, seconds) {
  $('prompt').value = desc;
  onPrompt();
  $('english').value = cap || '';
  $('promptHint').textContent = cap ? '已配英文提示词' : '中文自动转英文';
  setLength(seconds);
}
function preset(i) {
  const p = (isMusic() ? musicPresets : soundPresets)[i];
  if (isMusic()) {
    $('tempo').value = p[5];
    $('structure').value = p[6];
    $('meter').value = p[7];
  }
  setPrompt(p[2], p[3], p[4]);
  if (panel.open) panel.close();
}
function renderPresets() {
  const presets = isMusic() ? musicPresets : soundPresets;
  $('presets').innerHTML =
    presets
      .slice(0, 3)
      .map((p, i) => '<button data-p="' + i + '">' + icon(p[1]) + p[0] + '</button>')
      .join('') +
    '<button id="morePresets" title="全部预设">' +
    icon('more') +
    '</button>';
  $('presets')
    .querySelectorAll('[data-p]')
    .forEach((b) => (b.onclick = () => preset(b.dataset.p)));
  click('morePresets', () => {
    modal(
      '声音预设',
      presets
        .map(
          (p, i) =>
            '<button data-p="' +
            i +
            '" class="modalLine">' +
            icon(p[1]) +
            '<div>' +
            p[0] +
            '<small>' +
            p[2] +
            '</small></div></button>'
        )
        .join('')
    );
    body.querySelectorAll('[data-p]').forEach((b) => (b.onclick = () => preset(b.dataset.p)));
  });
}
renderPresets();
click('hideEng', () => ($('englishBox').hidden = true));
click('translate', async () => {
  const prompt = $('prompt').value.trim();
  if (!prompt) {
    $('prompt').focus();
    return toast('请先输入声音描述');
  }
  if (!$('englishBox').hidden) return ($('englishBox').hidden = true);
  $('translate').disabled = true;
  try {
    const cap = $('english').value.trim() || (await api('translate', { prompt })).caption;
    if ($('prompt').value.trim() !== prompt) return;
    $('english').value = cap;
    $('englishBox').hidden = false;
    $('promptHint').textContent = '已配英文提示词';
  } finally {
    $('translate').disabled = false;
  }
});

click('create', async () => {
  if (!canCreate()) return;
  const prompt = $('prompt').value.trim(),
    caption = $('english').value.trim(),
    seed = $('seed').value.trim();
  if (!prompt) {
    $('prompt').focus();
    return toast('请输入声音描述');
  }
  if (seed && (!/^\d+$/.test(seed) || Number(seed) > 4294967295))
    throw Error('随机种子应为 0 至 4294967295 的整数');
  const params = {
    prompt,
    caption,
    task: taskType,
    model: chosenModel().id,
    title: $('genTitle').value.trim(),
    steps: +$('steps').value,
    collection: $('generateCollection').value,
    duration: +$('duration').value,
    count,
    project: $('dest').value,
  };
  if (seed) params.seed = +seed;
  if (isMusic()) {
    params.structure = $('structure').value;
    params.meter = $('meter').value;
    if ($('tempo').value) params.bpm = $('tempo').valueAsNumber;
  }
  submitting = true;
  $('create').disabled = true;
  try {
    const j = await api('generate', params);
    desiredJob = j.id;
    if (scope !== all && scope !== params.project) await setScope(params.project);
    follows = true;
    favorites = false;
    $('search').value = '';
    ab = null;
    if (!caption && taskType === j.task && prompt === $('prompt').value.trim())
      $('english').value = j.base_caption;
    await refresh(true);
    toast('已加入生成队列');
  } finally {
    submitting = false;
    $('create').disabled = !canCreate();
  }
});
const jobLabel = {
  queued: '排队中',
  running: '生成中',
  done: '已完成',
  error: '生成失败',
  cancelled: '已取消',
};

async function reuse(item) {
  if (!item?.prompt) return;
  if (item.speech) return voiceStudio(item);
  follows = false;
  setMode('create');
  changeTask(item.type === 'music' ? 'music' : 'sfx');
  $('dest').value = selectedProject(item);
  await loadModels(item.model);
  setPrompt(item.prompt, item.base_caption || item.caption, item.requested_duration ?? item.duration);
  $('genTitle').value = item.title.slice(0, 70);
  if (isMusic()) {
    $('meter').value = item.music?.meter || '4/4';
    $('tempo').value = item.music?.bpm || '';
    $('structure').value = item.music?.structure || 'loop';
  }
  $('seed').value = item.seed ?? '';
  $('steps').value = item.steps ?? 8;
  $('generateCollection').value = item.collection || '';
  $('englishBox').hidden = !item.caption;
  count = 1;
  countButtons();
  $('prompt').focus();
  toast('已填入提示词和参数，生成会保留原声');
}
click('reuse', () => reuse(current));
function jobUI() {
  const pending = state.jobs.filter((j) => ['queued', 'running'].includes(j.status));
  const j = pending.find((j) => j.status === 'running') || pending[0];
  $('pending').hidden = !j;
  $('pending').textContent = pending.length;
  $('job').hidden = !j;
  if (j) {
    $('job').innerHTML =
      '<div class="labelLine"><span class="itemTitle">' +
      jobLabel[j.status] +
      ' · ' +
      esc(j.title) +
      '</span><span>' +
      j.done +
      '/' +
      j.count +
      '</span><button class="small plain" id="cancelNow">取消</button></div><progress max="' +
      j.count +
      '" ' +
      (j.done ? 'value="' + j.done + '"' : '') +
      '></progress>';
    click('cancelNow', async () => {
      await api('cancel', { id: j.id });
      await refresh(true);
    });
  }
  const recent = state.jobs
    .flatMap((task) => task.ids.map((id, k) => ({ title: task.title + ' · ' + (k + 1), id })))
    .slice(0, 8);
  $('recent').innerHTML = recent.length
    ? '<h3>近期生成</h3>' +
      recent
        .map(
          (r) =>
            '<button class="modalLine" data-result="' +
            esc(r.id) +
            '">' +
            icon('wave') +
            '<span class="itemTitle">' +
            esc(r.title) +
            '</span>' +
            icon('right') +
            '</button>'
        )
        .join('')
    : '';
  $('recent')
    .querySelectorAll('[data-result]')
    .forEach((b) => (b.onclick = safe(() => choose(b.dataset.result))));
  if (panel.open && $('jobsList')) jobsModal().catch(report);
  const mine = state.jobs.find((task) => task.id === desiredJob);
  if (!mine) return;
  if (follows && !active && mine.ids.length && selected !== mine.ids.at(-1)) {
    choose(mine.ids.at(-1)).catch(report);
  }
  if (!['queued', 'running'].includes(mine.status)) {
    desiredJob = null;
    toast(
      mine.status === 'error'
        ? mine.error
        : mine.status === 'done'
          ? '已生成 ' + mine.done + (mine.task === 'music' ? ' 段音乐' : ' 条音效')
          : '任务已取消',
      mine.status === 'error'
    );
  }
}
async function jobsModal() {
  const jobs = await api('jobs');
  modal(
    '生成任务 · ' + jobs.length,
    '<div id="jobsList">' +
      (jobs
        .map((j) => {
          const busy = ['queued', 'running'].includes(j.status);
          const action = busy
            ? '<button class="soft" data-cancel="' + esc(j.id) + '">取消</button>'
            : j.ids.length
              ? '<button class="soft" data-batch="' + esc(j.id) + '">查看素材</button>'
              : '';
          return (
            '<div class="modalLine"><div><b class="itemTitle">' +
            esc(j.title) +
            '</b><small>' +
            when(j.created) +
            ' · ' +
            (j.archived ? '旧工作台 · ' : '') +
            (j.speech ? esc(`${j.speech.profile.name} · ${j.speech.scene} · `) : '') +
            (j.model ? esc(j.model.split('/').at(-1).replace('stable-audio-3-', '')) + ' · ' : '') +
            esc(jobLabel[j.status]) +
            ' ' +
            j.done +
            ' / ' +
            j.count +
            '</small>' +
            (j.error ? '<div class="error">' + esc(j.error) + '</div>' : '') +
            '</div><div class="spacer"></div>' +
            (!busy && !j.archived && ['error', 'cancelled'].includes(j.status) && j.done < j.count
              ? '<button class="soft" data-retry="' + esc(j.id) + '">补生成</button>'
              : '') +
            action +
            '</div>'
          );
        })
        .join('') || '<p>还没有生成任务。</p>') +
      '</div>'
  );
  body.querySelectorAll('[data-retry]').forEach(
    (b) =>
      (b.onclick = safe(async () => {
        b.disabled = true;
        try {
          const j = await api('retry', { id: b.dataset.retry });
          desiredJob = j.id;
          follows = true;
          await refresh(true);
        } finally {
          b.disabled = false;
        }
      }))
  );
  body.querySelectorAll('[data-cancel]').forEach(
    (b) =>
      (b.onclick = safe(async () => {
        await api('cancel', { id: b.dataset.cancel });
        await refresh(true);
      }))
  );
  body.querySelectorAll('[data-batch]').forEach(
    (b) =>
      (b.onclick = safe(async () => {
        panel.close();
        await filterBy('batch', b.dataset.batch);
      }))
  );
}
click('queue', jobsModal);
