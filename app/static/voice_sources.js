'use strict';

function referenceAudio(id) {
  return `<audio controls preload="metadata" aria-label="样声试听" src="/api/voices/reference/${encodeURIComponent(id)}?${esc(new URLSearchParams({ project }))}"></audio>`;
}

function displaySource() {
  const ref = actor?.reference;
  showPerformances();
  for (const id of ['emotion', 'pace', 'direction']) $(id).closest('label').hidden = !!ref;
  $('referenceTiming').hidden = !ref;
  $('presetTip').hidden = !!ref;
  $('pinnedVoice').hidden = !ref;
  $('pinnedVoice').innerHTML =
    ref && !bank.reference_errors[ref.id]
      ? `<div class="vLine"><b>${icon('pin')}固定样声</b><span class="voiceN">${esc(ref.sha256.slice(0, 8))}</span></div>${referenceAudio(ref.id)}`
      : '';
  if (ref && bank.reference_errors[ref.id]) {
    $('pinnedVoice').textContent = '样声缺失或损坏，请从备份恢复，或编辑音色另存新版本。';
    $('pinnedVoice').classList.add('error');
  } else $('pinnedVoice').classList.remove('error');
  if (ref && !narration()) $('script').placeholder = '输入台词，每行一句。可在下方排练或选择情绪。';
  else drawType();
}

function switchVoiceTab(on, off) {
  for (const id of [on, off]) {
    $(id).classList.toggle('chosen', id === on);
    $(id).setAttribute('aria-pressed', String(id === on));
  }
}

function referenceForm() {
  const link = (m, text) =>
    `<a href="/models?${esc(new URLSearchParams({ project, from: 'voice', task, model: m.slug }))}">${text} ${icon('right')}</a>`;
  return `<div id="referencePane" hidden>
   <label>项目样声<select id="referenceSelect"></select></label>
   <div id="referenceCard"></div>
   <div id="sourceEditor" hidden>
    <div class="segments sourceTabs">
     <button id="fromDesign">${icon('magic')}原创设计</button>
     <button id="fromLibrary">${icon('library')}素材库</button>
    </div>
    <div id="originalFields">
      <label>声线描述<textarea id="refStyle" maxlength="360" rows="2" placeholder="例如，成熟沉静的女声，中低音，吐字清晰、节奏舒缓。普通话。"></textarea></label>
      <div class="fields">
       <label>样声名称<input type="text" id="refName" maxlength="60" placeholder="例如，守夜人 · 低声"></label>
       <label>种子<input type="number" id="refSeed" min="0" max="4294967295" placeholder="随机"></label>
      </div>
      <label>试读原文<input type="text" id="refScript" maxlength="72" value="风已经停了。天亮之前，我们还要翻过前面那座山。"></label>
      <p class="hint">VoiceDesign · 建议用两句自然的短句。生成的 3–20 秒样声会保存在该项目，可重复试选。${bank.design.available ? '' : link(bank.design, '安装设计模型')}</p>
    </div>
    <div id="libraryFields" hidden>
      <p class="hint">先将有权使用的独白 WAV 导入本项目。选 3–20 秒干净的人声，逐字填写听到的内容。</p>
      <div class="sampleRow">
       <input id="refSearch" type="search" placeholder="搜索当前项目原件" aria-label="搜索当前项目原件">
       <button id="findReference" class="soft">搜索</button>
      </div>
      <label>可用原件<select id="refItem"></select></label>
      <div class="vLine" id="refNav" hidden><button id="refPrev" class="soft small">上一页</button><span id="refPage" class="voiceN"></span><button id="refNext" class="soft small">下一页</button></div>
      <div id="itemPlayer"></div>
      <label>样声名称<input type="text" id="importLabel" maxlength="60" placeholder="版本与说话风格"></label>
      <label>逐字稿<input type="text" id="refTranscript" maxlength="180" placeholder="与原件说的内容一致"></label>
      <label>授权来源与范围<input type="text" id="referenceRights" maxlength="220" placeholder="记录许可依据、用途和期限"></label>
      <label class="refConsent"><input type="checkbox" id="refConsent">我确认有权用这段声音和文本合成语音</label>
    </div>
    <button id="recordReference" class="soft"></button>
   </div>
   <p class="hint" id="referenceNote">Base 依据固定样声和逐字稿合成。保存前请检查原文和读音，确认音色合适。${bank.clone.available ? '' : link(bank.clone, '安装克隆模型')}</p>
   </div>`;
}

function bindSource(base, design, changed) {
  const select = $('referenceSelect'),
    record = $('recordReference'),
    source = bank,
    owner = project;
  let library = false,
    pending = false,
    page = 0,
    serial = 0;
  const valid = () => select.isConnected && panel.open && project === owner;
  const render = () => {
    const ref = source.references.find((r) => r.id === select.value);
    $('sourceEditor').hidden = !!ref;
    $('referenceCard').innerHTML = ref
      ? `<div class="vLine">
        <span class="voiceN">${ref.origin === 'design' ? '原创 · 种子 ' + ref.seed : '素材库 · 已确认授权'} · ${ref.duration.toFixed(2)} s</span>
        <button class="plain small" id="anotherSource">${icon('plus')}新样声</button>
       </div>${referenceAudio(ref.id)}
       <p>${esc(ref.prompt)}</p><details><summary>${ref.origin === 'design' ? '声线描述' : '授权记录'}</summary><p>${esc(ref.style ?? ref.rights)}</p></details>`
      : '';
    if (ref)
      click('anotherSource', () => {
        select.value = '';
        render();
      });
    for (const a of body.querySelectorAll('audio')) a.pause();
    changed();
  };
  const populate = (id) => {
    select.innerHTML =
      option('', '＋ 新建样声') +
      source.references
        .map((r) => option(r.id, r.label + ' · ' + r.duration.toFixed(1) + ' s · ' + r.id.slice(-5)))
        .join('');
    select.value = source.references.some((ref) => ref.id === id) ? id : '';
    render();
  };
  const ready = () => {
    record.disabled =
      pending ||
      (library
        ? !(
            $('refItem').value &&
            $('refConsent').checked &&
            $('referenceRights').value.trim() &&
            $('importLabel').value.trim() &&
            $('refTranscript').value.trim()
          )
        : !source.design.available);
    record.textContent = pending ? '正在制作样声…' : library ? '保存授权样声' : '生成原创样声';
  };
  const itemChanged = () => {
    const id = $('refItem').value;
    $('itemPlayer').innerHTML = id
      ? `<audio controls aria-label="原件试听" preload="metadata" src="/api/audio/${encodeURIComponent(id)}"></audio>`
      : '';
    $('refConsent').checked = false;
    $('refTranscript').value = $('referenceRights').value = $('importLabel').value = '';
    ready();
  };
  async function search(offset = 0) {
    const attempt = ++serial;
    const part = await api(
      'items?' + new URLSearchParams({ project: owner, q: $('refSearch').value, limit: 50, offset })
    );
    if (!valid() || attempt !== serial) return;
    const eligible = part.items.filter((it) => it.project === owner && it.duration >= 3 && it.duration <= 20);
    $('refItem').innerHTML =
      option('', eligible.length ? '请选择录音' : '本页没有合适的原件') +
      eligible.map((it) => option(it.id, it.title + ' · ' + it.duration.toFixed(1) + ' s')).join('');
    $('refNav').hidden = part.total <= 50;
    page = offset;
    $('refPage').textContent = `${1 + Math.floor(offset / 50)} / ${Math.ceil(part.total / 50)}`;
    $('refPrev').disabled = !offset;
    $('refNext').disabled = offset + 50 >= part.total;
    itemChanged();
  }
  const chooseOrigin = (useLibrary) => {
    library = useLibrary;
    const on = library ? 'fromLibrary' : 'fromDesign',
      off = library ? 'fromDesign' : 'fromLibrary';
    switchVoiceTab(on, off);
    $('originalFields').hidden = library;
    $('libraryFields').hidden = !library;
    $('itemPlayer').querySelector('audio')?.pause();
    ready();
    if (library && !$('refItem').options.length) return search();
  };
  const chooseMode = (fixed) => {
    switchVoiceTab(fixed ? 'useReference' : 'usePreset', fixed ? 'usePreset' : 'useReference');
    $('presetPane').hidden = fixed;
    $('referencePane').hidden = !fixed;
    for (const a of body.querySelectorAll('audio')) a.pause();
    changed();
  };
  click('useReference', () => chooseMode(true));
  click('usePreset', () => chooseMode(false));
  click('fromDesign', () => chooseOrigin(false));
  click('fromLibrary', () => chooseOrigin(true));
  click('findReference', () => search());
  click('refPrev', () => search(page - 50));
  click('refNext', () => search(page + 50));
  $('refItem').onchange = itemChanged;
  $('libraryFields').oninput = ready;
  select.onchange = render;
  click('recordReference', async () => {
    const data = { project: owner };
    if (library) {
      Object.assign(data, {
        item: $('refItem').value,
        label: $('importLabel').value,
        prompt: $('refTranscript').value,
        rights: $('referenceRights').value,
        consent: $('refConsent').checked,
      });
    } else {
      if (!$('refSeed').reportValidity()) return;
      Object.assign(data, {
        label: $('refName').value.trim() || $('actorName').value.trim(),
        prompt: $('refScript').value,
        style: $('refStyle').value,
      });
      if (!data.label || !data.style.trim() || !data.prompt.trim())
        throw Error('请填写样声名称、声线描述和试读原文。');
      if ($('refSeed').value !== '') data.seed = $('refSeed').valueAsNumber;
    }
    pending = true;
    ready();
    $('message').textContent = '';
    takeAudio.pause();
    try {
      const row = await api(library ? 'voices/reference' : 'voices/design', data);
      source.references.unshift(row);
      if (!valid()) return;
      $('refConsent').checked = false;
      if (!$('referencePane').hidden && !select.value) populate(row.id);
      else populate(select.value);
      $('referenceCard').scrollIntoView({ block: 'nearest' });
    } finally {
      pending = false;
      if (valid()) ready();
    }
  });
  populate(base?.reference?.id || (!design && source.references[0]?.id));
  chooseOrigin(false);
  chooseMode(design || !!base?.reference);
}
