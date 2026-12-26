'use strict';

// Drafts stay in page memory, keyed by workspace project and task. Never put scripts in URLs.
const urlParams = new URLSearchParams(location.search);
const drafts = new Map(),
  characterDrafts = new Map(),
  takeAudio = $('listen');
const names = { voice: '配音', narration: '旁白' };
const speakerName = (s) =>
  s
    .split('_')
    .map((w) => w[0].toUpperCase() + w.slice(1))
    .join(' ');
const activeVoiceModel = () => (actor?.reference ? bank?.clone : bank?.model);
const actorTone = (p) => p.reference?.label ?? speakerName(p.speaker);
const choices = (values) => values.map((v) => option(v, v)).join('');
const profileFields = ['emotion', 'pace'];
const scriptFields = [
  'script',
  'pronunciation',
  'performance',
  'protection',
  'contrast',
  'autoMode',
  'directorData',
  'scene',
  'split',
  'takeName',
  'groupName',
  'direction',
  'pauseMs',
  'copies',
  'takeSeed',
  ...profileFields,
];
const busyJob = (j) => ['queued', 'running'].includes(j.status);
const pad = (n) => String(n).padStart(2, '0');
const draftKeyFor = (p, t) => JSON.stringify([p, t]);
let project = '',
  task = 'voice',
  bank,
  actor,
  result,
  following,
  planTimer,
  pollTimer,
  filterTimer;
let bankRequest = 0,
  planRequest = 0,
  listRequest = 0,
  itemRequest = 0,
  jobRequest = 0;
let loading = false,
  submitting = false,
  prepared = null,
  firstRow = 0,
  stopAt = null;
const perPage = 5;
const narration = () => task === 'narration';
const family = (name) => bank.profiles.filter((p) => p.name === name);
const latest = () => [...new Set(bank.profiles.map((p) => p.name))].map((n) => family(n)[0]);
const valuesOf = (fields) => Object.fromEntries(fields.map((id) => [id, $(id).value]));
const fill = (fields) => Object.entries(fields).forEach(([id, value]) => ($(id).value = value ?? ''));
const formKey = () => draftKeyFor(project, task);
const actorKey = (name) => JSON.stringify([project, task, name]);
const problem = (message, model = false) => {
  $('voiceProblem').hidden = !message;
  $('voiceProblem').innerHTML =
    esc(message) +
    (model ? `<a href="${esc($('voiceModel').getAttribute('href'))}">模型管理 ${icon('right')}</a>` : '');
};
function remember() {
  if (bank && !loading) {
    const draft = { profile: actor?.id, fields: valuesOf(scriptFields) };
    drafts.set(formKey(), draft);
    if (actor) characterDrafts.set(actorKey(actor.name), draft);
  }
}
function updateLinks(source) {
  const query = new URLSearchParams({ project, task });
  if (actor) query.set('profile', actor.id);
  if (source) query.set('item', source);
  $('voiceModel').href =
    '/models?' +
    new URLSearchParams({ ...Object.fromEntries(query), from: 'voice', model: activeVoiceModel().slug });
  $('backLibrary').href = '/?' + new URLSearchParams({ project });
  history.replaceState(null, '', '/voice?' + query);
}
function drawType() {
  for (const [id, chosen] of [
    ['roleMode', !narration()],
    ['narrationMode', narration()],
  ]) {
    $(id).setAttribute('aria-pressed', String(chosen));
    $(id).classList.toggle('chosen', chosen);
  }
  $('scriptLabel').textContent = narration() ? '旁白原文' : '台词原文';
  $('script').placeholder = narration()
    ? '粘贴旁白。选择空行分段时，同段的多行字幕会连续朗读。'
    : '输入角色说的话，每行一句。表演提示写在下方指令中。';
  $('script').rows = narration() ? 7 : 5;
  $('sceneField').hidden = narration();
  $('splitField').hidden = !narration();
  $('filterScene').hidden = narration();
  $('synthesize').querySelector('span').textContent = '生成' + names[task];
}
function avatar(p) {
  const index = p.reference
    ? parseInt(p.reference.id.slice(-4), 16)
    : Object.keys(bank.speakers).indexOf(p.speaker);
  return `<span aria-hidden="true" class="avatar" data-color="${index % 6}">${p.name ? esc([...p.name][0]) : icon('mic')}</span>`;
}
function centerActor() {
  const list = $('actorList');
  const selected = list.querySelector('[aria-pressed=true]');
  if (!selected) return;
  const a = selected.getBoundingClientRect(),
    b = list.getBoundingClientRect();
  if (a.left < b.left || a.right > b.right) list.scrollLeft += a.left - b.left + (a.width - b.width) / 2;
  if (a.top < b.top || a.bottom > b.bottom) list.scrollTop += a.top - b.top + (a.height - b.height) / 2;
}
window.addEventListener('resize', centerActor);
function drawCast() {
  const list = latest();
  $('actorCount').textContent = list.length;
  $('actorList').innerHTML = list.length
    ? list
        .map((p) => {
          const chosen = p.name === actor?.name,
            show = chosen ? actor : p;
          return `<button class="actor" aria-pressed="${chosen}" data-actor="${p.id}">${avatar(show)}
     <span class="rowLabels"><b>${esc(p.name)}</b><small>${show.reference ? '固定 · ' : ''}${esc(actorTone(show))}</small></span><span class="voiceN">v${show.version}</span></button>`;
        })
        .join('')
    : `<p>可选下方预设，或为角色设计专属声线。</p>` +
      Object.entries(bank.speakers)
        .map(
          ([speaker, desc]) =>
            `<button class="actor" data-preset="${speaker}">${avatar({ speaker })}<span class="rowLabels"><b>${speakerName(speaker)}</b><small>${esc(desc)}</small></span>${icon('right')}</button>`
        )
        .join('');
  centerActor();
  $('versions').hidden = !actor;
  if (actor) {
    const chain = family(actor.name);
    $('revision').innerHTML = chain
      .map((v, i) => option(v.id, `v${v.version} · ${actorTone(v)}${i === 0 ? ' · 最新' : ''}`))
      .join('');
    $('revision').value = actor.id;
    $('actorStyleText').textContent = actor.reference
      ? ''
      : [actor.style, actor.emotion, actor.pace + '语速'].filter(Boolean).join(' · ');
    const readings = Object.entries(actor.readings);
    $('dictionaryText').textContent = readings.length
      ? '读音词典 · ' + readings.map(([word, sound]) => word + ' → ' + sound).join('、')
      : '';
    $('editVoice').title = `以 v${actor.version} 为基础保存新版本`;
  }
  $('historyFilter').disabled = !actor;
  if (!actor) $('historyFilter').value = 'project';
}
function chooseActor(id, reset = true) {
  actor = bank.profiles.find((p) => p.id === id) || bank.profiles[0];
  if (reset) {
    fill({ emotion: actor?.emotion ?? '平静', pace: actor?.pace ?? '自然' });
    $('historyFilter').value = actor ? 'actor' : 'project';
  }
  drawCast();
  updateLinks();
  renderModel();
  resetDirector();
  displaySource();
  schedulePlan();
}
function renderModel() {
  const m = activeVoiceModel();
  $('engineLabel').textContent = m.available
    ? actor?.reference
      ? 'Base · 固定声线'
      : 'CustomVoice · 预设'
    : '语音模型未就绪';
  $('voiceModel').classList.toggle('ready', m.available);
  $('voiceModel').title = m.name + (m.available ? ' · ' + m.revision.slice(0, 10) : '');
  problem(m.available ? '' : '语音模型未就绪。' + m.reason + '。仍可保存音色和预览分段。', !m.available);
}
function resetList() {
  following = null;
  jobRequest++;
  clearTimeout(pollTimer);
  $('progressBox').hidden = true;
  $('filterText').value = '';
  $('filterScene').value = '';
  firstRow = 0;
  showResult(null);
  return loadList(true);
}
function blankScript() {
  fill({
    scene: bank.scenes[0],
    split: 'line',
    script: '',
    pronunciation: '',
    performance: '',
    protection: 'natural',
    contrast: '',
    autoMode: 'manual',
    directorData: '',
    takeName: '',
    direction: '',
    groupName: '',
    copies: '1',
    takeSeed: '',
    pauseMs: narration() ? '400' : '200',
  });
}
function activateMode(next, id) {
  const prev = actor?.id;
  task = next;
  drawType();
  const saved = drafts.get(formKey());
  chooseActor(id || saved?.profile || prev);
  if (saved && !id) fill(saved.fields);
  else blankScript();
  schedulePlan();
}
async function loadProject(name, id, item) {
  const request = ++bankRequest;
  remember();
  loading = true;
  prepared = null;
  setReady();
  $('newVoice').disabled = $('designVoice').disabled = $('batchOpen').disabled = true;
  $('voiceProject').disabled = true;
  $('newProject').disabled = true;
  let next;
  try {
    next = await api('voices?' + new URLSearchParams({ project: name }));
  } finally {
    if (request === bankRequest) {
      loading = false;
      $('voiceProject').disabled = false;
      $('voiceProject').value = project;
      $('newProject').disabled = false;
      $('newVoice').disabled = $('designVoice').disabled = $('batchOpen').disabled = !bank;
    }
  }
  if (request !== bankRequest) return;
  bank = next;
  $('protection').innerHTML = strategyChoices();
  $('contrast').innerHTML = strategyChoices(true);
  actor = null;
  project = name;
  $('newVoice').disabled = $('designVoice').disabled = $('batchOpen').disabled = false;
  $('voiceProject').innerHTML = selectOptions(project);
  $('scene').innerHTML = choices(bank.scenes);
  $('filterScene').innerHTML = option('', '全部用途') + choices(bank.scenes);
  $('pace').innerHTML = choices(bank.paces);
  activateMode(task, id);
  await resetList();
  if (request !== bankRequest) return;
  if (item) await reuseTake(item);
  else resumeJobs();
}
async function changeMode(next) {
  if (loading || !bank || task === next) return;
  remember();
  activateMode(next);
  await resetList();
  resumeJobs();
}
async function changeActor(id) {
  if (loading || actor?.id === id) return;
  const next = bank.profiles.find((p) => p.id === id);
  if (!next) return;
  const switched = actor && actor.name !== next.name;
  remember();
  const saved = switched && characterDrafts.get(actorKey(next.name));
  chooseActor(saved?.profile || id);
  if (saved) fill(saved.fields);
  else if (switched) blankScript();
  schedulePlan();
  await resetList();
  resumeJobs();
}
$('actorList').onclick = safe(async (e) => {
  const button = e.target.closest('button');
  if (!button) return;
  if (button.dataset.preset) return editVoice(null, button.dataset.preset);
  await changeActor(button.dataset.actor);
});
$('voiceProject').onchange = safe(() => loadProject($('voiceProject').value));
$('revision').onchange = safe(() => changeActor($('revision').value));
click('roleMode', () => changeMode('voice'));
click('narrationMode', () => changeMode('narration'));
click('newProject', () => {
  modal(
    '新建项目',
    `<label>项目名称<input type="text" id="projectName" maxlength="64" autocomplete="off"></label>
 <button class="primary" id="createProject">创建并切换</button>`
  );
  $('projectName').focus();
  click('createProject', async () => {
    const result = await api('project', { name: $('projectName').value });
    state = await api('summary');
    panel.close();
    await loadProject(result.project);
  });
});
function actorSettings() {
  const readings = Object.create(null);
  for (const row of $('actorReadings').value.split('\n')) {
    if (!row.trim()) continue;
    const parts = row.split('=').map((s) => s.trim());
    if (parts.length !== 2 || parts.some((s) => !s) || Object.hasOwn(readings, parts[0]))
      throw Error('每行填写一组 原词=读法，原词不可重复。');
    readings[parts[0]] = parts[1];
  }
  if (!$('referencePane').hidden) {
    const reference = $('referenceSelect').value;
    if (!reference) throw Error('请先生成或选择一条样声。');
    return { project, reference, readings };
  }
  return {
    speaker: $('actorSpeaker').value,
    style: $('actorStyle').value,
    pace: $('actorPace').value,
    emotion: $('actorEmotion').value || '平静',
    readings,
  };
}
function editVoice(base = null, speaker = 'uncle_fu', design = false) {
  const head = base && family(base.name)[0];
  const revision = head ? head.version + 1 : 1;
  modal(
    base ? '编辑音色 · ' + base.name : '新建角色音色',
    `
   <div class="segments sourceTabs">
    <button id="usePreset">预设音色</button>
    <button id="useReference">固定声线</button>
   </div>
    <label>角色或旁白名称<input type="text" id="actorName" maxlength="32" placeholder="例如，巡夜人" ${base ? 'readonly' : ''}></label>
    <div id="presetPane"><label>预设音色<select id="actorSpeaker">${Object.entries(bank.speakers)
      .map(([k, d]) => option(k, speakerName(k) + ' · ' + d))
      .join('')}</select></label>
   <p class="hint" id="speakerInfo"></p>
   <label>角色设定<textarea rows="2" id="actorStyle" maxlength="160" placeholder="例如，沉着的守夜人，声音低厚，说话干脆"></textarea></label>
   <div class="fields">
    <label>默认情绪<input type="text" id="actorEmotion" maxlength="24" list="emotions"></label>
    <label>默认语速<select id="actorPace">${choices(bank.paces)}</select></label>
   </div>
   </div>
   ${referenceForm()}
   <label>读音词典 <small>每行一组 原词=读法</small><textarea rows="2" id="actorReadings" placeholder="例如，行长=航掌" spellcheck="false"></textarea></label>
   <p class="hint">按最长词条替换实际读法，字幕保留原文。</p>
   <label for="sampleText">试音文字 <small>只写入试听缓存</small></label>
   <div class="sampleRow"><input type="text" id="sampleText" maxlength="60"><button class="soft" id="testVoice">${icon('play')}试音</button></div>
   <div id="sampleOutput" role="status"></div>
   <button class="primary" id="saveVoice">${icon('save')}${base ? '另存为 v' + revision + '，保留旧版' : '保存音色'}</button>`
  );
  const save = $('saveVoice'),
    test = $('testVoice');
  fill({
    actorName: base?.name,
    actorSpeaker: base?.reference ? speaker : (base?.speaker ?? speaker),
    actorStyle: base?.style,
    actorEmotion: base?.reference ? '平静' : base?.emotion || '平静',
    actorPace: base?.pace || '自然',
    actorReadings: Object.entries(base?.readings || {})
      .map((pair) => pair.join('='))
      .join('\n'),
    sampleText: [...($('script').value.trim().split('\n')[0] || '风停了。我们该出发了。')]
      .slice(0, 60)
      .join(''),
  });
  const label = () => {
    const voice = $('actorSpeaker').value;
    $('speakerInfo').textContent = ['dylan', 'eric'].includes(voice)
      ? '此预设带方言口音，请先试听。'
      : ['uncle_fu', 'serena', 'vivian'].includes(voice)
        ? '适合普通话，建议先试读一条角色台词。'
        : '此预设以外语为主，中文发音请先试听。';
  };
  $('actorSpeaker').onchange = label;
  label();
  if (!base) $('actorName').focus();
  let change = 0,
    testing = false,
    saving = false;
  const updateState = () => {
    if (!save.isConnected) return;
    const fixed = !$('referencePane').hidden;
    const noVoice = fixed && !$('referenceSelect').value;
    save.disabled = saving || noVoice;
    test.disabled = testing || noVoice || !(fixed ? bank.clone : bank.model).available;
  };
  body.oninput = () => {
    change++;
    $('sampleOutput').replaceChildren();
    updateState();
  };
  bindSource(base, design, body.oninput);
  click('testVoice', async () => {
    const data = { ...actorSettings(), prompt: $('sampleText').value },
      revision = change;
    takeAudio.pause();
    testing = true;
    updateState();
    $('sampleOutput').textContent = '正在用本机模型试音…';
    try {
      const r = await api('voices/preview', data);
      if (test.isConnected && panel.open && revision === change) {
        $('sampleOutput').innerHTML =
          `<audio controls preload="metadata" aria-label="试音结果" src="${esc(r.sample)}"></audio><p class="hint">${esc(r.caption)} · ${r.duration.toFixed(2)} s</p>`;
      }
    } finally {
      testing = false;
      updateState();
      if (test.isConnected && !$('sampleOutput').querySelector('audio')) $('sampleOutput').textContent = '';
    }
  });
  click('saveVoice', async () => {
    const data = { ...actorSettings(), name: $('actorName').value, project };
    if (head) data.previous = head.id;
    saving = true;
    updateState();
    try {
      const saved = await api('voices/save', data);
      if (!save.isConnected || data.project !== project) return;
      const refreshed = await api('voices?' + new URLSearchParams({ project }));
      if (data.project !== project || !save.isConnected) return;
      bank = refreshed;
      panel.close();
      await changeActor(saved.id);
      toast('已保存 ' + saved.name + ' · v' + saved.version);
    } finally {
      saving = false;
      updateState();
    }
  });
}
panel.addEventListener('close', () => {
  body.oninput = null;
  body.querySelectorAll('audio').forEach((a) => a.pause());
});
click('newVoice', () => editVoice());
click('designVoice', () => editVoice(null, 'uncle_fu', true));
click('batchOpen', () => openScriptBatch());
document.addEventListener(
  'play',
  (event) => {
    if (event.target instanceof HTMLAudioElement) {
      for (const a of document.querySelectorAll('audio')) if (a !== event.target) a.pause();
    }
  },
  true
);
click('editVoice', () => editVoice(actor));

function lineData() {
  const data = {
    project,
    task,
    profile: actor?.id,
    prompt: $('script').value,
    pronunciation: $('pronunciation').value,
    direction: actor?.reference ? '' : $('direction').value,
    scene: narration() ? '旁白' : $('scene').value,
    split: narration() ? $('split').value : 'line',
    pause_ms: $('pauseMs').valueAsNumber,
    pace: actor?.reference ? '自然' : $('pace').value,
    ...(actor?.reference ? directorData() : { emotion: $('emotion').value.trim() || actor?.emotion }),
  };
  return data;
}
function setReady() {
  $('synthesize').disabled =
    loading || submitting || !prepared || !activeVoiceModel()?.available || !!following;
}
function schedulePlan() {
  clearTimeout(planTimer);
  const request = ++planRequest;
  prepared = null;
  setReady();
  const length = [...$('script').value].length;
  const empty = !$('script').value.trim();
  const limit = bank.limits[task];
  const byParagraph = narration() && $('split').value === 'paragraph';
  $('characterCount').textContent = length + ' / ' + limit;
  $('splitHint').textContent = (byParagraph ? '空行分段，段内连读' : '换行分段') + ' · 长句自动拆分';
  $('scriptIssue').hidden = true;
  $('plan').replaceChildren();
  drawReadings();
  drawDirector();
  drawPerformance();
  $('spokenPreview').textContent = '';
  $('actualDirection').textContent = '';
  $('showPlan').disabled = empty || !actor;
  if (empty || !actor) {
    if (!actor) $('splitHint').textContent = '请先新建音色';
    return;
  }
  const data = lineData();
  planTimer = setTimeout(async () => {
    try {
      const ready = await api('voices/plan', data);
      if (request !== planRequest) return;
      const s = ready.speech;
      $('actualDirection').textContent = s.instruct
        ? '实际指令 · ' + s.instruct
        : s.beats
          ? s.beats.map((b, i) => i + 1 + ' · ' + directionLabel(b)).join(' / ')
          : s.performance
            ? '表演样声 · ' + s.performance.label + ' · ' + s.performance.id
            : '固定样声 · ' + actor.reference.label;
      $('spokenPreview').textContent = '送入模型 · ' + ready.caption;
      $('splitHint').textContent =
        `${s.segments.length} 段 · ${s.beats ? '分句表演' : byParagraph ? '段内连读' : '换行分段'}`;
      $('plan').innerHTML = s.segments
        .map(
          (cue, i) => `<div class="cue"><span class="voiceN">${pad(i + 1)}</span>
      <span>${esc(cue.text)}${cue.text !== cue.spoken ? `<small>读作　${esc(cue.spoken)}</small>` : ''}</span></div>`
        )
        .join('');
      prepared = data;
      setReady();
    } catch (e) {
      if (request !== planRequest) return;
      $('scriptIssue').textContent = e.message;
      $('scriptIssue').hidden = false;
    }
  }, 175);
}
for (const id of [
  'script',
  'pronunciation',
  'performance',
  'protection',
  'contrast',
  'autoMode',
  'directorData',
  'scene',
  'split',
  'emotion',
  'pace',
  'direction',
  'pauseMs',
])
  $(id).oninput = schedulePlan;
click('showPlan', () => {
  $('plan').hidden = !$('plan').hidden;
  $('showPlan').setAttribute('aria-expanded', String(!$('plan').hidden));
});
function resumeJobs() {
  const job = state.jobs.find(
    (j) =>
      !j.voice_batch &&
      j.project === project &&
      j.task === task &&
      busyJob(j) &&
      j.speech?.profile.id === actor?.id
  );
  if (job && !following) follow(job);
}
function follow(job) {
  const token = ++jobRequest;
  clearTimeout(pollTimer);
  following = job.id;
  setReady();
  const refresh = async (current) => {
    if (token !== jobRequest) return;
    const active = busyJob(current);
    const n = current.retake ? 1 : current.speech.segments.length;
    const done = current.done * n + (current.segment && !current.retake ? current.segment - 1 : 0);
    const label =
      current.status === 'queued'
        ? '排队中'
        : current.status === 'running'
          ? '生成中'
          : current.status === 'cancelled'
            ? '已取消'
            : '生成中断';
    const canRetry = !active && current.done < current.count && current.status !== 'done';
    $('progressBox').hidden = current.status === 'done';
    $('progressBox').innerHTML =
      `<div class="vLine"><span>${label} · ${current.retake ? `重录第 ${current.retake.part} 段 · ` : ''}${esc(current.speech.profile.name)} · ${current.done} / ${current.count}
     ${active && current.segment && !current.retake ? ` · 第 ${current.segment} / ${n} 段` : ''}</span>
     ${active || canRetry ? `<button id="jobAction" class="soft small">${active ? '取消' : '补生成'}</button>` : ''}</div>
     ${active ? `<progress max="${current.count * n}" value="${done}"></progress>` : ''}
     ${current.error ? `<div class="error">${esc(current.error)}</div>` : ''}`;
    if (active || canRetry)
      click('jobAction', async () => {
        $('jobAction').disabled = true;
        try {
          const next = await api(active ? 'cancel' : 'retry', { id: current.id });
          if (token === jobRequest) follow(next);
        } finally {
          if ($('jobAction')) $('jobAction').disabled = false;
        }
      });
    if (active) {
      const poll = async () => {
        if (token !== jobRequest) return;
        try {
          const next = await api('jobs/' + job.id);
          if (token === jobRequest) await refresh(next);
        } catch (e) {
          if (token === jobRequest && following) {
            $('progressBox').textContent = e.message + ' · 正在重连';
            pollTimer = setTimeout(poll, 2500);
          } else if (token === jobRequest) report(e);
        }
      };
      pollTimer = setTimeout(poll, 800);
      return;
    }
    following = null;
    setReady();
    state.jobs = state.jobs.filter((j) => j.id !== current.id);
    if (current.ids.length) {
      $('filterText').value = '';
      $('filterScene').value = '';
      firstRow = 0;
      await loadList(true, current.ids[0]);
      if (token === jobRequest) toast('已保存 ' + current.ids.length + ' 个候选');
    }
  };
  refresh(job).catch(report);
}
click('synthesize', async () => {
  if ($('synthesize').disabled || !prepared) return;
  if (!$('takeSeed').reportValidity()) return;
  const data = {
    ...prepared,
    title: $('takeName').value.trim(),
    count: Number($('copies').value),
    collection: $('groupName').value.trim(),
  };
  if ($('takeSeed').value !== '') data.seed = $('takeSeed').valueAsNumber;
  submitting = true;
  setReady();
  try {
    const job = await api('generate', data);
    state.jobs.unshift(job);
    if (task === job.task && job.project === project && actor?.id === data.profile) follow(job);
    else toast('已提交到 ' + proj(job.project));
  } finally {
    submitting = false;
    setReady();
  }
});
document.addEventListener('keydown', (e) => {
  if (!document.querySelector('dialog[open]') && e.key === 'Enter' && (e.ctrlKey || e.metaKey)) {
    e.preventDefault();
    $('synthesize').click();
  }
});
async function startVoice() {
  state = await api('summary');
  let name = urlParams.get('project') ?? '';
  const uid = urlParams.get('item');
  const item = uid ? await api('items/' + encodeURIComponent(uid)) : null;
  if (item && !item.speech) throw Error('请选择配音或旁白素材');
  if (item) name = item.project;
  if (name && !state.projects.includes(name)) name = '';
  task = item?.task || (urlParams.get('task') === 'narration' ? 'narration' : 'voice');
  await loadProject(name, item?.speech.profile.id || urlParams.get('profile'), item);
  if (urlParams.has('batch')) await openScriptBatch(urlParams.get('batch'));
}
initTakes();
startVoice().catch((e) => problem(e.message + ' · 请刷新页面重试'));
