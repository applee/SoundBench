'use strict';

// The field joins the other in-memory drafts. Only an explicit save creates a project preset.
const directedBeats = () => ($('directorData').value ? JSON.parse($('directorData').value) : null);
const rolePresets = () => (bank.directions || []).filter((p) => p.profile === actor?.id);
function strategyChoices(contrast = false) {
  return (
    (contrast ? option('', '不指定') : '') +
    Object.entries(bank.weights)
      .map(([k, w]) => option(k, bank.protection[k] + ' · ' + w * 100 + '%'))
      .join('')
  );
}
function syncStrategies(mode, contrast, enabled) {
  mode.disabled = contrast.disabled = !enabled;
  if (!enabled) mode.value = 'natural';
  const original = mode.querySelector('option[value="natural"]');
  if (original) original.textContent = enabled ? bank.protection.natural + ' · 100%' : '随原声';
  if (!enabled || contrast.value === mode.value) contrast.value = '';
  for (const o of contrast.options) o.disabled = o.value === mode.value;
}
function editableBeat(b) {
  return {
    text: b.text,
    stress: b.stress || '',
    pause_ms: b.pause_ms,
    protection: b.performance ? b.protection || 'natural' : 'natural',
    ...(b.performance && b.contrast ? { contrast: b.contrast } : {}),
    ...(b.performance ? { performance: b.performance.id || b.performance } : {}),
  };
}
function resetDirector() {
  fill({ directorData: '', protection: 'natural', contrast: '', autoMode: 'manual', presetName: '' });
  $('beatCards').dataset.value = '';
  $('cutBox').open = $('directions').open = false;
  $('guideChecks').dataset.key = '';
  $('presetList').innerHTML =
    option('', '选择预设') +
    rolePresets()
      .map((v) => option(v.id, v.name + ' · ' + v.steps.length + ' 段'))
      .join('');
}
function directorData() {
  const beats = directedBeats();
  const choice = beats
    ? { beats }
    : $('performance').value
      ? { performance: $('performance').value, protection: $('protection').value }
      : {};
  if (!beats && !narration() && choice.performance && $('contrast').value)
    choice.contrast = $('contrast').value;
  if (!narration() && $('autoMode').value === 'smart') choice.audition = true;
  return choice;
}
function splitScript() {
  return $('script')
    .value.trim()
    .split(/(?<=[。！？!?；;])(?=[^。！？!?；;])/u);
}
function setBeats(parts, settings = directedBeats() || []) {
  const original = $('script').value.trim();
  if (
    !original ||
    original.includes('\n') ||
    parts.length > 8 ||
    parts.some((s) => !s.trim()) ||
    parts.join('') !== original
  )
    throw Error('请填写单行对白，用换行标出 1–8 段。只改断句，请保留原文和标点。');
  const beats = parts.map((text, i) => {
    const current = settings[i] || {
      performance: $('performance').value,
      protection: $('protection').value,
      contrast: $('contrast').value,
    };
    return editableBeat({
      ...current,
      text,
      stress: current.text === text ? current.stress : '',
      pause_ms: i === parts.length - 1 ? 0 : (current.pause_ms ?? $('pauseMs').valueAsNumber),
    });
  });
  $('directorData').value = JSON.stringify(beats);
  $('cutBox').open = false;
  schedulePlan();
}
function beatCards(beats) {
  const host = $('beatCards');
  if (host.dataset.value === $('directorData').value) return;
  host.dataset.value = $('directorData').value;
  $('cutText').value = beats.map((b) => b.text).join('\n');
  host.innerHTML = beats
    .map(
      (b, i) => `<div class="beatCard">
  <div class="beatLine"><b>${pad(i + 1)}</b>${esc(b.text)}</div>
  <div class="directorModes">
   <label>表演样声<select data-beat-lead>${$('performance').innerHTML}</select></label>
   <label>声线策略<select data-beat-mode>${$('protection').innerHTML}</select></label>
   <label>同种子对照档<select data-beat-contrast>${strategyChoices(true)}</select></label>
   <label>重音词<input data-beat-stress maxlength="32" placeholder="可选 · 填本段原词"></label>
   ${i + 1 < beats.length ? '<label>段后停顿 · ms<input type="number" data-beat-pause step="1" min="0" max="3000"></label>' : '<small class="beatEnd">末段 · 自然收尾</small>'}
  </div></div>`
    )
    .join('');
  [...host.children].forEach((card, i) => {
    const b = beats[i],
      lead = card.querySelector('[data-beat-lead]'),
      mode = card.querySelector('[data-beat-mode]'),
      contrast = card.querySelector('[data-beat-contrast]'),
      stress = card.querySelector('[data-beat-stress]'),
      pause = card.querySelector('[data-beat-pause]');
    if (b.performance && !actorPerformances().some((g) => g.id === b.performance))
      lead.add(new Option('样声不可用，请重新选择', b.performance));
    lead.value = b.performance || '';
    mode.value = b.protection;
    contrast.value = b.contrast || '';
    syncStrategies(mode, contrast, !!lead.value);
    stress.value = b.stress;
    if (pause) pause.value = b.pause_ms;
    card.oninput = () => {
      syncStrategies(mode, contrast, !!lead.value);
      beats[i] = editableBeat({
        text: b.text,
        performance: lead.value,
        protection: mode.value,
        contrast: contrast.value,
        stress: stress.value,
        pause_ms: pause ? pause.valueAsNumber : 0,
      });
      host.dataset.value = $('directorData').value = JSON.stringify(beats);
      schedulePlan();
    };
  });
}
function drawDirector() {
  const fixed = !!actor?.reference;
  const beats = directedBeats();
  const selected = beats || [{ performance: $('performance').value }];
  const keys = [...new Set(selected.map((b) => b.performance).filter(Boolean))];
  $('director').hidden = !fixed;
  $('directToggle').hidden = narration();
  $('directToggle').setAttribute('aria-pressed', String(!!beats));
  $('directToggle').textContent = beats ? '整句表演' : '分句表演';
  $('beatEditor').hidden = !beats;
  $('pauseMs').closest('label').hidden = !!beats;
  $('performance').disabled = !!beats;
  $('performance').hidden = !!beats;
  $('protectionField').hidden = !!beats;
  $('contrastField').hidden = !!beats || narration();
  if (!beats) syncStrategies($('protection'), $('contrast'), !!keys.length);
  const paired = !narration() && (beats ? beats.some((b) => b.contrast) : !!$('contrast').value);
  $('autoField').hidden = narration();
  const available = fixed && !narration() && !!keys.length;
  $('autoMode').disabled = !available || paired;
  if (!available) $('autoMode').value = 'manual';
  else if (paired) $('autoMode').value = 'smart';
  const smart = $('autoMode').value === 'smart';
  $('copies').disabled = smart;
  if (smart) $('copies').value = '2';
  let note = beats ? '重音由停顿引导，字幕保留原文。' : '';
  note += keys.length
    ? '百分比表示排练样声在音色向量中的权重。0% 沿用原声，100% 随排练。'
    : '选择排练样声即可设置声线策略。';
  if (paired) note += ' 两版使用相同种子，只切换指定的档位。清空对照档可恢复手动录制。';
  if (smart) note += ' 智能候选先录两版，发现声线风险等问题时再补两版。';
  $('strategyNote').textContent = note;
  if (beats) {
    beatCards(beats);
    $('splitHint').textContent = '分句表演 · ' + beats.length + ' 段';
  } else $('beatCards').dataset.value = '';
  showGuideChecks($('guideChecks'), fixed ? keys : []);
}
click('directToggle', () => {
  if (directedBeats()) {
    $('directorData').value = '';
    schedulePlan();
  } else setBeats(splitScript());
});
click('resetCuts', () => setBeats(splitScript()));
click('applyCuts', () => setBeats($('cutText').value.split('\n')));
click('saveDirection', async () => {
  const owner = actor,
    source = bank;
  if (!prepared?.beats) throw Error('请先检查分句与读音');
  const data = {
    name: $('presetName').value.trim(),
    project,
    profile: owner.id,
    beats: prepared.beats,
    prompt: prepared.prompt,
    pronunciation: prepared.pronunciation,
  };
  const row = await api('voices/directions', data);
  if (source !== bank || owner !== actor) return;
  if (!bank.directions.some((p) => p.id === row.id)) {
    bank.directions.unshift(row);
    $('presetList').add(new Option(row.name + ' · ' + row.steps.length + ' 段', row.id));
  }
  $('presetList').value = row.id;
  toast('已保存本角色版本的表演预设');
});
click('applyDirection', () => {
  const entry = rolePresets().find((r) => r.id === $('presetList').value);
  const beats = directedBeats();
  if (!entry || entry.steps.length !== beats.length) throw Error('请选择与当前段数一致的角色预设');
  setBeats(
    beats.map((b) => b.text),
    entry.steps.map((step, i) => ({ ...step, text: beats[i].text, stress: beats[i].stress }))
  );
});
function showGuideChecks(host, ids, run = false) {
  const source = bank,
    owner = project,
    key = JSON.stringify([project, ...ids]);
  if (host.dataset.key === key && !run) return;
  host.dataset.key = key;
  host.hidden = !ids.length;
  host.replaceChildren();
  if (!ids.length) return;
  const box = document.createElement('div');
  box.className = 'guideChecks';
  host.append(box);
  async function load(saved) {
    box.innerHTML = `<span role="status">${saved ? '读取排练记录…' : '正在对照原始样声…'}</span>`;
    try {
      const { report } = await api('voices/assess', { project: owner, guides: ids, saved });
      if (!box.isConnected || bank !== source) return;
      if (report) {
        box.innerHTML =
          `<b>排练预检 · ${report.rows.length} 条</b>` +
          report.rows
            .map((row) => {
              const guide = source.performances.find((g) => g.id === row.id),
                peer = report.plan.references[row.nearest];
              const warn = row.early_burst || row.status !== 'closest';
              return `<div class="guideVerdict ${warn ? 'warn' : ''}">${esc(guide?.label || row.id)} · ${esc(assessmentLabels[row.status])}${row.early_burst ? ' · 检查开头' : ''}${peer && warn ? ' · 对照 ' + esc(peer.name) : ''}</div>`;
            })
            .join('') +
          (report.rows.some((r) => r.early_burst || r.status !== 'closest')
            ? '<small>请先复听，再考虑重排样声或使用声线优先。预检不改变选版。</small>'
            : '<small>评估仅反映与角色样声的相对距离。请试听确认表演。</small>');
        return;
      }
      box.replaceChildren();
    } catch (e) {
      if (!box.isConnected) return;
      box.innerHTML = '<span class="error">' + esc(e.message) + '</span>';
    }
    const btn = document.createElement('button');
    btn.type = 'button';
    btn.className = 'soft small';
    btn.dataset.checkGuides = '';
    btn.textContent = '预检排练样声 · ' + ids.length + ' 条';
    btn.onclick = () => load(false);
    box.append(btn);
  }
  load(!run);
}
