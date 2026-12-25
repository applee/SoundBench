'use strict';

const params = new URLSearchParams(location.search);
const back = new URLSearchParams();
for (const k of ['create', 'project', 'item']) if (params.has(k)) back.set(k, params.get(k));
const fromVoice = params.get('from') === 'voice';
for (const key of ['task', 'profile']) if (fromVoice && params.has(key)) back.set(key, params.get(key));
$('backStudio').href = (fromVoice ? '/voice' : '/') + (back.size ? '?' + back : '');
if (fromVoice) $('backStudio').lastChild.textContent = '返回配音台';
const command = (action, opts = {}) => api('model-manager', { action, ...opts });
const traits = {
  medium: ['Medium', '音效与音乐', 'wave'],
  'small-sfx': ['Small SFX', '游戏音效', 'magic'],
  'small-music': ['Small Music', '背景音乐', 'music'],
  'qwen3-tts-customvoice': ['CustomVoice', '预设配音与旁白', 'mic'],
  'qwen3-tts-voicedesign': ['VoiceDesign', '原创声线', 'magic'],
  'qwen3-tts-base': ['Base', '样声克隆', 'wave'],
  translation: ['OPUS-MT', '中文提示词', 'languages'],
};
const phases = {
  prepare: '正在准备',
  download: '下载中',
  source: '正在复制',
  reuse: '正在复用',
  verify: '校验中',
};
const statuses = {
  done: '已安装',
  paused: '已暂停',
  failed: '未完成',
  cancelled: '已取消',
  publishing: '正在登记',
  pausing: '正在暂停',
  cancelling: '正在取消',
};
const resumable = (j) => ['paused', 'failed'].includes(j.status);
const finished = (j) => ['done', 'cancelled'].includes(j.status);
const running = (j) => !resumable(j) && !finished(j);
const currentVersion = (m) => m.versions.find((v) => v.active);
const selectedModel = () => catalogue.models.find((m) => m.slug === picked);
const shortRev = (rev) => esc(rev?.slice(0, 10) || '未知修订');
const external = (link, title) =>
  `<a href="${esc(link)}" target="_blank" rel="noopener noreferrer">${esc(title)}${icon('external')}</a>`;
const pretty = (n) =>
  n >= 1e9
    ? (n / 1e9).toFixed(2) + ' GB'
    : n >= 1e6
      ? (n / 1e6).toFixed(1) + ' MB'
      : n >= 1e3
        ? (n / 1e3).toFixed(1) + ' KB'
        : n + ' B';
const status = (m) => {
  const active = currentVersion(m);
  if (!active) return m.versions.length ? ['待启用', ''] : ['未安装', ''];
  if (active.issue) return ['待修复', 'attention'];
  if (m.runtime_issue) return ['缺依赖', 'attention'];
  return ['已启用', 'ready'];
};
const badge = (m) => {
  const [label, kind] = status(m);
  return `<span class="modelState ${kind}">${label}</span>`;
};
let picked = params.get('model'),
  catalogue,
  poller,
  revision = 0;
async function working(button, title, task) {
  if (button.disabled) return;
  const before = button.innerHTML;
  button.disabled = true;
  button.textContent = title;
  try {
    await task();
  } finally {
    if (button.isConnected) {
      button.disabled = false;
      button.innerHTML = before;
    }
  }
}
function entry(m) {
  const [label, purpose, symbol] = traits[m.slug];
  return `<button data-model="${m.slug}" data-slug="${m.slug}" aria-pressed="${m.slug === picked}">
 <span class="modelMark">${icon(symbol)}</span>
 <span class="modelLabel"><b>${label}</b><small>${purpose}</small></span>
 ${badge(m)}</button>`;
}
function drawList() {
  const models = catalogue.models;
  $('catalogue').innerHTML =
    '<h2>音频生成</h2>' +
    models
      .filter((m) => m.slug !== 'translation')
      .map(entry)
      .join('') +
    '<h2>辅助工具</h2>' +
    models
      .filter((m) => m.slug === 'translation')
      .map(entry)
      .join('');
}
$('catalogue').onclick = (e) => {
  const button = e.target.closest('[data-model]');
  if (!button) return;
  picked = button.dataset.model;
  params.set('model', picked);
  history.replaceState(null, '', '/models?' + params);
  for (const b of $('catalogue').querySelectorAll('button'))
    b.setAttribute('aria-pressed', String(b === button));
  drawDetail();
};
function artwork(m) {
  // A decorative diagram, never shown as a measured waveform.
  const variant = Object.keys(traits).indexOf(m.slug);
  let d = '';
  for (let i = 0; i < 80; i++) {
    const t = i / 80;
    const envelope = 0.55 + 0.45 * Math.sin(t * 12 - variant);
    const amp =
      2 +
      envelope *
        (22 * Math.sin(t * 16 + variant) ** 2 + 11 * Math.sin(t * 39) ** 2 + 7 * Math.cos(t * 231) ** 2);
    d += 'M' + i * 4 + ' ' + (45 - amp).toFixed(1) + 'v' + (amp * 2).toFixed(1);
  }
  return `<svg class="modelArt" viewBox="0 0 320 90" aria-hidden="true"><path d="${d}"/></svg>`;
}
function versionRow(m, v) {
  const original = v.slot === 'original';
  const flag = v.active ? '<span class="current">当前</span>' : '';
  const info = v.issue ? `<p class="attention">${esc(v.issue)}</p>` : '';
  const canUse = !v.active && !v.issue;
  const verify = v.verified
    ? '<button class="small good" title="重新校验" data-action="verify">校验通过</button>'
    : `<button class="soft small" data-action="verify">${icon('check')}校验文件</button>`;
  return `<div class="versionLine" data-slot="${esc(v.slot)}">
 <div><div class="modelTools"><b>${original ? '原有目录' : esc(when(v.created)) + ' 安装'}</b>${flag}<code title="${esc(v.revision)}">${shortRev(v.revision)}</code></div>
 <code class="filePath">${esc(v.path)}</code>${info}</div>
 <div class="modelTools">${verify}
 ${catalogue.picker && v.path ? `<button class="icon" data-action="reveal" title="在访达中显示" aria-label="在访达中显示">${icon('folder')}</button>` : ''}
 ${!v.active && !v.issue && !m.runtime_issue ? `<button class="soft small" data-action="test">${m.slug === 'translation' ? '测试' : '试音'}</button>` : ''}
 ${canUse ? `<button class="soft small" data-action="use">${original ? '切回原版' : '启用此版'}</button>` : ''}
 </div></div>`;
}
function drawDetail() {
  const m = selectedModel(),
    active = currentVersion(m);
  const issue = active?.issue,
    available = active && !issue && !m.runtime_issue;
  const versions = [...m.versions].sort((a, b) => Number(b.active) - Number(a.active));
  const newer = m.latest && m.latest.revision !== (active?.revision || m.revision);
  const downloading = issue ? '修复文件' : '手动下载';
  const voice = m.tasks.includes('voice') || m.tasks.includes('design');
  const test = m.slug === 'translation' ? '测试翻译' : '生成试音';
  const link = m.slug === 'translation' ? '原始模型' : '模型来源';
  const pending = catalogue.jobs.find((j) => j.model === m.slug && !finished(j));
  const locked = pending ? 'disabled' : '';
  $('modelDetails').dataset.slug = m.slug;
  $('modelDetails').innerHTML = `
 <div class="modelBlock modelIntro">
   ${artwork(m)}
   <div class="modelLead"><h2>${esc(m.name)}</h2>${badge(m)}</div>
   <p>${esc(m.purpose)}${m.slug === 'qwen3-tts-base' ? ' 此处试音只检查模型能否发声。请到配音台绑定样声，再试听克隆效果。' : ''}</p>
   <div class="specs"><span>${icon('chip')}${esc(m.hardware)}</span><span>${icon('drive')}${pretty(m.size)} 安装包</span></div>
   <div class="modelActions">
    ${available ? `<button class="primary" id="probeModel" data-action="test" ${catalogue.testing ? 'disabled' : ''}>${icon(m.slug === 'translation' ? 'languages' : 'play')}${catalogue.testing ? '测试中…' : test}</button>` : ''}
    <button class="${available ? 'soft' : 'primary'}" id="downloadModel" data-action="download" ${locked}>${icon('export')}${downloading}</button>
    ${voice ? `<button class="soft" data-action="voice">${icon('mic')}配音台</button>` : ''}
    <button class="soft" id="offlineModel" data-action="offline" ${locked}>${icon('folder')}离线安装</button>
    <button class="quiet" id="checkUpdate" data-action="check" title="联网读取公开仓库的最新修订">${icon('loop')}检查更新</button>
   </div>
   ${pending ? '<p class="compactText">已有安装任务，请在上方继续或取消。</p>' : ''}
   ${m.runtime_issue ? `<div class="modelNote">${esc(m.runtime_issue)}。仍可管理模型文件。</div>` : ''}
   ${m.latest ? `<div class="compactText modelLine"><span>${esc(when(m.latest.checked))} 检查 · ${newer ? '来源有不同修订' : '已与来源一致'} <code>${shortRev(m.latest.revision)}</code></span>${newer ? `<button data-action="update" class="soft small" ${locked}>预览更新 · ${pretty(m.latest.size)}</button>` : ''}</div>` : ''}
 </div>
 <div class="modelBlock">
   <div class="modelLine"><h3>本机版本</h3><span class="subtle">${versions.length ? '切换前会完整校验' : '尚未安装'}</span></div>
   ${versions.length ? versions.map((v) => versionRow(m, v)).join('') : '<p class="compactText">可手动下载，也可以从现有模型文件夹离线安装。安装后可在这里校验和切换。</p>'}
 </div>
 <div class="modelBlock">
  <h3>来源与许可</h3>
  <div class="pinned">${external(m.source, m.repo)} <span class="subtle">内置修订 <code title="${esc(m.revision)}">${shortRev(m.revision)}</code></span></div>
  <p class="compactText">${esc(m.terms)}。${external(m.terms_url, link)} ${voice ? '' : m.slug !== 'translation' ? external('https://ai.google.dev/gemma/terms', 'Gemma 条款') : external('https://creativecommons.org/licenses/by/4.0/', 'CC BY 4.0')}</p>
  <p class="compactText">${voice ? 'MLX 转换版本来自 mlx-community。' : m.slug === 'translation' ? '转换版本来自 hoahoang62729。' : 'Powered by Stability AI。'}使用和分发前请分别核对模型、依赖和输出的许可。</p>
 </div>`;
}

function folderEntry(id, value) {
  return `<div class="folderEntry"><input id="${id}" type="text" autocomplete="off" spellcheck="false" aria-label="本机文件夹" placeholder="粘贴本机文件夹的完整路径" value="${esc(value)}">
 ${catalogue.picker ? '<button class="soft" id="browse">' + icon('folder') + '选择文件夹</button>' : ''}</div>`;
}
function picker(id) {
  if ($('browse'))
    click('browse', (e) =>
      working(e.currentTarget, '选择中…', async () => {
        const field = $(id);
        const result = await command('pick');
        if (result.path) field.value = result.path;
      })
    );
}
click('storage', () => {
  modal(
    '更改安装位置',
    `<p>请选择已存在的本机目录。只影响下一次安装，已有模型、正在安装的版本和素材都留在原处。</p>
 ${folderEntry('storagePath', catalogue.target)}
 <p class="compact">默认目录<br><code>${esc(catalogue.root)}</code></p>
 <button id="defaultStorage" class="soft small">恢复默认路径</button>
 <button id="saveStorage" class="primary">保存位置</button>`
  );
  picker('storagePath');
  click('defaultStorage', () => {
    $('storagePath').value = catalogue.root;
  });
  click('saveStorage', (e) =>
    working(e.currentTarget, '正在检查…', async () => {
      const folder = $('storagePath').value.trim();
      if (!folder) throw Error('请指定安装目录');
      await command('storage', { path: folder === catalogue.root ? '' : folder });
      panel.close();
      await refresh();
      toast('已更新后续安装的位置');
    })
  );
});
function offline(m) {
  const choices = new Map([[m.revision, '内置修订']]);
  for (const v of m.versions) if (v.revision && !choices.has(v.revision)) choices.set(v.revision, '本机修订');
  if (m.latest && !choices.has(m.latest.revision)) choices.set(m.latest.revision, '已检查修订');
  modal(
    '离线安装',
    `<strong>${esc(m.name)}</strong>
 <p>选择包含权重与 config.json 的解压目录，或其上一级目录。使用实际文件，不支持符号链接和压缩包。</p>
 ${choices.size > 1 ? `<label>校验清单<select id="offlineVersion">${[...choices].map(([rev, title]) => option(rev, title + ' · ' + shortRev(rev))).join('')}</select></label>` : ''}
 ${folderEntry('sourcePath', '')}
 <p class="compact">仅从本机复制并校验，不访问网络，不移动原文件。缺少的辅助文件可从本机已安装版本复用。</p>
 <button class="primary" id="previewOffline">校验文件并预览</button>`
  );
  if ($('offlineVersion')) $('offlineVersion').value = currentVersion(m)?.revision || m.revision;
  picker('sourcePath');
  click('previewOffline', (e) =>
    working(e.currentTarget, '正在校验文件…', async () => {
      const source = $('sourcePath').value.trim();
      if (!source) throw Error('请选择模型目录');
      await preview(m, { mode: 'offline', source, revision: $('offlineVersion')?.value || m.revision });
    })
  );
}
function breakdown(label, n, kind = '') {
  return `<div class="modelLine"><span>${label}</span><b class="${kind}">${pretty(n)}</b></div>`;
}
async function preview(m, options) {
  const req = { model: m.slug, activate: !currentVersion(m), ...options };
  const offline = req.mode === 'offline';
  const plan = await command('plan', req);
  const title = offline ? '确认离线安装' : plan.download_bytes ? '确认手动下载' : '从本机文件创建副本';
  const buttonText = plan.download_bytes ? '开始下载 · ' + pretty(plan.download_bytes) : '开始本机安装';
  modal(
    title,
    `<div class="modelLine"><b>${esc(m.name)}</b><code>${shortRev(plan.revision)}</code></div>
 <p>${offline ? '离线目录' : '公开来源'}<br>${offline ? `<code>${esc(plan.source)}</code>` : external(plan.origin, m.repo)}</p>
 <p>安装位置<br><code>${esc(plan.target)}</code></p>
 <div class="planGrid">
 ${breakdown('预计下载', plan.download_bytes, plan.download_bytes ? '' : 'good')}
 ${offline ? breakdown('离线文件', plan.source_bytes) : ''}
 ${breakdown('本机复用', plan.reuse_bytes)}
 ${breakdown('独立副本所需空间', plan.size)}
 ${breakdown('当前可用空间', plan.free_bytes, plan.fits ? 'good' : 'attention')}
 </div>
 <details><summary>查看 ${plan.inputs.length} 个文件</summary>${plan.inputs.map((f) => `<div class="modelLine"><code>${esc(f.path)}</code><span class="subtle">${{ source: '离线', reuse: '复用', download: '下载' }[f.kind]} · ${pretty(f.size)}</span></div>`).join('')}</details>
 ${plan.fits ? '' : '<p class="modelNote">可用空间不足，请先更改安装位置。</p>'}
 <p class="compact">保留所有现有版本。${offline ? '缺文件时停止，不会联网。' : '开始前请先查看模型和编码器许可。'}${plan.revision !== m.revision ? '该修订尚未随工作台验证，建议先单独试用。' : ''}</p>
 <label class="confirmLabel"><input id="enableInstalled" type="checkbox" ${plan.activate ? 'checked' : ''}>校验通过后启用，供后续任务使用</label>
 <button id="confirmInstall" class="primary" ${plan.fits ? '' : 'disabled'}>${buttonText}</button>`
  );
  $('enableInstalled').onchange = safe(async (e) => {
    const box = e.target;
    $('confirmInstall').disabled = true;
    box.disabled = true;
    await preview(m, { ...req, activate: box.checked });
  });
  click('confirmInstall', (e) =>
    working(e.currentTarget, '正在提交…', async () => {
      await command('start', { ...req, token: plan.token });
      panel.close();
      await refresh();
      toast('安装任务已提交');
    })
  );
}
async function testModel(m, slot) {
  const translation = m.slug === 'translation';
  modal(
    translation ? '测试翻译' : '生成试音',
    `<b>${esc(m.name)}</b><p id="probeProgress">正在校验文件并加载模型，首次运行可能稍久。可关闭窗口，测试将在后台完成。</p><p>测试结果只放到本机缓存，不会写入素材库和生产记录。</p>`
  );
  const box = $('probeProgress');
  const result = await command('test', { model: m.slug, slot });
  if (!panel.open || !box.isConnected) {
    toast('模型测试完成');
    return;
  }
  modal(
    translation ? '翻译结果' : '试听样例',
    `<div class="modelLine"><b>${esc(m.name)}</b><code>${shortRev(result.revision)}</code></div>
 ${
   translation
     ? `<p>${esc(result.prompt)}</p>`
     : `<audio controls preload="metadata" src="${esc(result.sample)}"></audio>
 <p>${result.duration.toFixed(1)} 秒　·　${result.sample_rate / 1000} kHz　·　${result.channels === 1 ? '单声道' : '双声道'}　·　${result.peak_db.toFixed(1)} dBFS</p>`
 }
 <p>${esc(result.caption)}</p><p class="compact">仅供运行测试，不写入素材库。</p>`
  );
}
panel.addEventListener('close', () => body.querySelector('audio')?.pause());
$('modelDetails').onclick = safe(async (e) => {
  const b = e.target.closest('[data-action]');
  if (!b) return;
  const m = selectedModel(),
    model = m.slug,
    action = b.dataset.action;
  const slot = b.closest('[data-slot]')?.dataset.slot || currentVersion(m)?.slot;
  if (action === 'voice') {
    location.href = fromVoice
      ? $('backStudio').href
      : '/voice?' + new URLSearchParams({ project: params.get('project') || '' });
    return;
  }
  if (action === 'offline') return offline(m);
  if (action === 'download' || action === 'update')
    return working(b, '正在核对本机文件…', () =>
      preview(m, {
        mode: 'download',
        revision: action === 'update' ? m.latest.revision : currentVersion(m)?.revision || m.revision,
      })
    );
  if (action === 'use' && !confirm('校验并切换 ' + m.name + ' 的版本？已排队任务和历史记录不变。')) return;
  const label = {
    verify: '正在校验…',
    test: '测试中…',
    use: '正在校验…',
    check: '正在检查…',
    reveal: '打开中…',
  }[action];
  await working(b, label, async () => {
    try {
      if (action === 'test') return await testModel(m, slot);
      await command(action, { model, slot });
      if (action === 'verify') toast('全部文件校验通过');
      if (action === 'use') toast('已切换版本');
    } finally {
      await refresh();
    }
  });
});

function transferRow(j) {
  const label = traits[j.model][0],
    done = finished(j);
  const progress = Math.min(100, Math.floor((j.completed / j.size) * 100));
  const stateLabel = statuses[j.status] || phases[j.phase] || '处理中';
  return `<div class="transfer" data-job="${esc(j.id)}">
  <div class="modelLine">
    <div class="modelTools"><b>${label}</b><span class="subtle">${j.mode === 'offline' ? '离线安装' : '手动安装'} · ${stateLabel}${done ? ' · ' + esc(when(j.updated)) : ' · ' + progress + '%'}</span></div>
    <div class="modelTools">
      ${done ? `<code>${shortRev(j.revision)}</code>` : `<span class="subtle">${pretty(j.completed)} / ${pretty(j.size)}</span>`}
      ${j.status === 'running' ? '<button class="soft small" data-command="pause">暂停</button>' : ''}
      ${resumable(j) ? `<button class="soft small" data-command="resume">${j.status === 'failed' ? '重试' : '继续'}</button>` : ''}
      ${j.status === 'running' || resumable(j) ? '<button class="small" data-command="cancel">取消</button>' : ''}
    </div>
  </div>
  ${
    done
      ? ''
      : `<progress max="${j.size}" value="${j.completed}" aria-label="安装进度"></progress>
  ${j.download_bytes ? `<p class="subtle">网络下载 ${pretty(j.downloaded || 0)} / ${pretty(j.download_bytes)}</p>` : ''}
  <p class="subtle">${esc(j.file)} ${j.file ? ' · ' : ''}${esc(j.target)}</p>`
  }
  ${j.error ? `<p class="attention">${esc(j.error)}</p>` : ''}
 </div>`;
}
function drawTransfers() {
  const jobs = catalogue.jobs.filter((j) => !finished(j));
  const old = catalogue.jobs.filter(finished);
  $('transfers').hidden = !jobs.length;
  $('transfers').innerHTML = jobs.map(transferRow).join('');
  $('past').hidden = !old.length;
  $('past').innerHTML = `<button id="installHistory">${icon('history')}安装记录 · ${old.length}</button>`;
  click('installHistory', () => modal('安装记录', old.map(transferRow).join('')));
}
$('transfers').onclick = safe(async (e) => {
  const button = e.target.closest('[data-command]');
  if (!button) return;
  const action = button.dataset.command,
    id = button.closest('[data-job]').dataset.job;
  if (action === 'cancel' && !confirm('取消本次安装并清理它的临时文件？已安装版本与来源文件都会保留。'))
    return;
  await working(button, '处理中…', async () => {
    await command(action, { id });
    await refresh();
  });
});
async function refresh(poll = false) {
  const number = ++revision;
  clearTimeout(poller);
  try {
    const next = await api('model-manager');
    if (number !== revision) return;
    const settled =
      poll && catalogue.jobs.some((j) => running(j) && next.jobs.some((n) => n.id === j.id && finished(n)));
    const wasTesting = catalogue?.testing;
    catalogue = next;
    if (!selectedModel()) picked = catalogue.models[0].slug;
    $('storage').disabled = false;
    $('storageLocation').innerHTML = '<bdi dir="ltr">' + esc(catalogue.target) + '</bdi>';
    $('storageLocation').title = catalogue.target;
    $('diskFree').textContent = catalogue.storage_error ? '不可用' : pretty(catalogue.free_bytes) + ' 可用';
    $('problem').textContent = [catalogue.storage_error, ...catalogue.warnings].filter(Boolean).join(' · ');
    $('problem').hidden = !$('problem').textContent;
    drawTransfers();
    if (!poll || settled || wasTesting !== next.testing) {
      drawList();
      drawDetail();
    }
    if (settled) toast('安装任务已结束，原有版本已保留');
    if (next.jobs.some(running) || next.testing) poller = setTimeout(() => refresh(true), 900);
  } catch (err) {
    if (number !== revision) return;
    $('problem').textContent = err.message + ' · 正在重试';
    $('problem').hidden = false;
    poller = setTimeout(() => refresh(), 3500);
  }
}
async function initModels() {
  try {
    state = await api('ping');
    await refresh();
  } catch (err) {
    $('problem').textContent = err.message + ' · 正在重新连接';
    $('problem').hidden = false;
    poller = setTimeout(initModels, 3500);
  }
}
window.addEventListener('focus', () => {
  if (catalogue && !panel.open) refresh();
});
initModels();
