'use strict';

// Number occurrences in the untouched script just like the Python planner.
// These controls edit the rules, never the original dialogue.
const readingRules = () =>
  $('pronunciation')
    .value.split(/[;；\n]/)
    .map((s) => s.trim())
    .filter(Boolean);
function drawReadings() {
  const chars = Array.from($('script').value.normalize('NFC'));
  const seen = new Map(),
    rules = readingRules(),
    controls = [];
  const selected = new Map(rules.map((r) => r.split('=').map((t) => t.trim())));
  for (const [pos, c] of chars.entries()) {
    const sounds = bank.polyphones[c];
    if (!sounds) continue;
    const n = (seen.get(c) || 0) + 1;
    seen.set(c, n);
    const key = c + '#' + n;
    const value = (selected.get(key) ?? selected.get(c))?.toLowerCase();
    const left = chars.slice(Math.max(0, pos - 4), pos).join('');
    const right = chars.slice(pos + 1, pos + 5).join('');
    controls.push(`<label class="pronRow"><span>${esc(left)}<strong>${esc(c)}</strong>${esc(right)}</span>
    <select data-hint="${key}" aria-label="${c} 第 ${n} 处读音">
    <option value="">默认读法</option>
    ${Object.entries(sounds)
      .map(
        ([tone, glyph]) =>
          `<option value="${tone}" ${tone === value ? 'selected' : ''}>${tone} · ${esc(glyph)}</option>`
      )
      .join('')}
    ${value && !Object.hasOwn(sounds, value) ? `<option selected value="${esc(value)}">自定 · ${esc(value)}</option>` : ''}
    </select></label>`);
  }
  $('readingGrid').innerHTML = controls.join('');
  $('readingCount').textContent =
    (controls.length ? controls.length + ' 处可选' : '本句读法') +
    (rules.length ? ' · ' + rules.length + ' 条设置' : '');
  $('clearReadings').disabled = !rules.length;
}
$('readingGrid').onchange = (e) => {
  const key = e.target.dataset.hint;
  if (!key) return;
  const [letter] = key.split('#');
  const rules = [];
  // When editing one occurrence of an all-occurrences hint, keep its other readings.
  for (const rule of readingRules()) {
    const [word, value] = rule.split('=').map((v) => v.trim());
    if (word === key) continue;
    if (word !== letter || !value) {
      rules.push(rule);
      continue;
    }
    for (const select of $('readingGrid').querySelectorAll('[data-hint]')) {
      const id = select.dataset.hint;
      if (id !== key && id.startsWith(letter + '#')) rules.push(id + '=' + value);
    }
  }
  if (e.target.value) rules.push(key + '=' + e.target.value);
  if (rules.length > 64 || rules.join(';').length > $('pronunciation').maxLength) {
    drawReadings();
    toast('拆分后读音设置过多，请先在本句读音中缩小范围。', true);
    return;
  }
  $('pronunciation').value = rules.join(';');
  schedulePlan();
  $('readingGrid').querySelector(`[data-hint="${key}"]`)?.focus({ preventScroll: true });
};
click('clearReadings', () => {
  $('pronunciation').value = '';
  schedulePlan();
});

function actorPerformances() {
  return bank.performances.filter((r) => r.profile === actor?.id);
}
function showPerformances(selected = '') {
  const choices = actorPerformances();
  $('performance').innerHTML =
    option('', '随原样声') +
    choices
      .map((r) => option(r.id, r.emotion + ' · ' + r.duration.toFixed(1) + ' s · ' + r.id.slice(0, 5)))
      .join('');
  if (selected && !choices.some((r) => r.id === selected))
    $('performance').add(new Option('样声不可用，请重新选择', selected));
  $('performance').value = selected;
}
function rehearsalInfo(lead) {
  return `种子 ${lead.seed}${lead.tail_pad_ms ? ' · 尾部补白 ' + lead.tail_pad_ms + ' ms' : ''}`;
}
function drawPerformance() {
  const lead = !directedBeats() && actorPerformances().find((r) => r.id === $('performance').value);
  const region = $('performanceListen');
  if (region.dataset.sample === (lead?.id || '')) return;
  region.dataset.sample = lead?.id || '';
  region.hidden = !lead;
  region.innerHTML = lead
    ? `<div class="vLine"><b>${esc(lead.emotion)} · 试演</b>
 <button class="plain small" id="copyLead">复制样声 ID</button></div>${referenceAudio(lead.id)}
 <details><summary>示范台词与参数</summary><p>${esc(lead.script)}</p>
 ${lead.prompt !== lead.script ? `<p>朗读 · ${esc(lead.prompt)}</p>` : ''}
 <p class="hint">${rehearsalInfo(lead)}</p></details>`
    : '';
  if (lead)
    click('copyLead', async () => {
      await navigator.clipboard.writeText(lead.id);
      toast('表演样声 ID 已复制');
    });
}

function openRehearsal() {
  const current = actor,
    owner = project,
    source = bank;
  if (!current?.reference) return;
  const moods = source.rehearsals;
  modal(
    '情绪排练 · ' + current.name + ' v' + current.version,
    `
 <div class="rehearsalIntro"><b>先用原声线读一句，再用这段表演录制台词。</b>
 <p>情绪名称只用于分组。示范句的用词、标点和种子会改变语气，正文和字幕保持原样。</p></div>
 <div id="moodOptions">${Object.keys(moods)
   .map((m) => `<button class="soft small" data-mood="${esc(m)}">${esc(m)}</button>`)
   .join('')}</div>
 <div class="vFields">
 <label>情绪名称<input id="rehearsalMood" type="text" maxlength="24"></label>
 <label>排练种子<input id="rehearsalSeed" type="number" min="0" max="4294967295" value="71" required></label></div>
 <label>示范台词<textarea id="rehearsalLine" maxlength="72" rows="3" spellcheck="false"></textarea></label>
 <p class="hint">使用本角色词典。请只写要读的内容，目标 3–20 秒。先听清有无漏字、尾音和串音，再选用。</p>
 <button class="primary" id="rehearsalSave">${icon('mic')}排练并保存样声</button>
 <section id="auditioned"></section>
 <p class="hint">仅对当前音色版本生效。多次排练均会保留，批量录制可指定样声 ID。</p>`
  );
  const btn = $('rehearsalSave'),
    answer = $('auditioned'),
    field = $('rehearsalLine'),
    mood = $('rehearsalMood');
  const select = (m) => {
    mood.value = m;
    field.value = moods[m];
    for (const node of document.querySelectorAll('[data-mood]'))
      node.setAttribute('aria-pressed', String(node.dataset.mood === m));
  };
  select('激昂');
  $('moodOptions').onclick = (e) => {
    if (e.target.dataset.mood) select(e.target.dataset.mood);
  };
  mood.oninput = () => {
    for (const n of document.querySelectorAll('[data-mood]'))
      n.setAttribute('aria-pressed', String(n.dataset.mood === mood.value.trim()));
  };
  btn.disabled = !source.clone.available;
  if (!source.clone.available) answer.textContent = '需要本机 Base 模型。' + source.clone.reason;
  click('rehearsalSave', async () => {
    const seed = $('rehearsalSeed');
    if (!seed.reportValidity()) return;
    if (!mood.value.trim() || !field.value.trim()) throw Error('请填写情绪名称和示范台词。');
    const data = {
      profile: current.id,
      project: owner,
      emotion: mood.value.trim(),
      prompt: field.value.trim(),
      seed: seed.valueAsNumber,
    };
    btn.disabled = true;
    answer.textContent = '正在用原声线排练…';
    $('message').textContent = '';
    try {
      const row = await api('voices/rehearse', data);
      if (source === bank) bank.performances.unshift(row);
      if (source !== bank || actor !== current) return;
      showPerformances($('performance').value);
      if (directedBeats()) {
        $('beatCards').dataset.value = '';
        schedulePlan();
      }
      if (!answer.isConnected || !panel.open) {
        toast('已保存表演样声 · ' + row.emotion);
        return;
      }
      answer.innerHTML = `<p><b>${esc(row.emotion)}</b> · ${row.duration.toFixed(2)} s · ${rehearsalInfo(row)}</p>
        <p>${esc(row.prompt)}</p>${referenceAudio(row.id)}
        <div id="newGuideChecks"></div>
        <button class="soft" id="rehearsalUse">${icon('check')}用于当前台词</button>`;
      showGuideChecks($('newGuideChecks'), [row.id]);
      click('rehearsalUse', () => {
        if (directedBeats()) {
          $('beatCards').dataset.value = '';
          panel.close();
          schedulePlan();
          toast('排练已保存，请在要使用的分句中选择。');
          return;
        }
        $('performance').value = row.id;
        panel.close();
        schedulePlan();
      });
      answer.scrollIntoView({ block: 'nearest' });
    } catch (e) {
      if (answer.isConnected && panel.open) answer.textContent = e.message;
      else toast(e.message, true);
    } finally {
      btn.disabled = false;
    }
  });
}
click('openRehearsal', openRehearsal);
