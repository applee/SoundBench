'use strict';
const presets = [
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
function setLength(t) {
  $('duration').value = clamp(+t, 0.3, 60);
  $('length').value = $('duration').value;
  range($('length'));
}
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
  $('create').querySelector('span').textContent = '生成 ' + count + ' 条音效';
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
  const p = presets[i];
  setPrompt(p[2], p[3], p[4]);
  if (panel.open) panel.close();
}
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
  if (!state.model?.available) return;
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
    steps: +$('steps').value,
    collection: $('generateCollection').value,
    duration: +$('duration').value,
    count,
    project: $('dest').value,
  };
  if (seed) params.seed = +seed;
  $('create').disabled = true;
  try {
    const j = await api('generate', params);
    desiredJob = j.id;
    if (scope !== all && scope !== params.project) await setScope(params.project);
    follows = true;
    favorites = false;
    $('search').value = '';
    ab = null;
    if (!caption && prompt === $('prompt').value.trim()) $('english').value = j.caption;
    await refresh(true);
    toast('已加入生成队列');
  } finally {
    $('create').disabled = !state.model?.available;
  }
});
const jobLabel = {
  queued: '排队中',
  running: '生成中',
  done: '已完成',
  error: '生成失败',
  cancelled: '已取消',
};

function reuse(item) {
  if (!item?.prompt) return;
  follows = false;
  setMode('create');
  setPrompt(item.prompt, item.caption, item.requested_duration ?? item.duration);
  $('seed').value = item.seed ?? '';
  $('steps').value = item.steps ?? 8;
  $('dest').value = selectedProject(item);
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
          ? '已生成 ' + mine.done + ' 条音效'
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
            esc(jobLabel[j.status]) +
            ' ' +
            j.done +
            ' / ' +
            j.count +
            '</small>' +
            (j.error ? '<div class="error">' + esc(j.error) + '</div>' : '') +
            '</div><div class="spacer"></div>' +
            action +
            '</div>'
          );
        })
        .join('') || '<p>还没有生成任务。</p>') +
      '</div>'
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
