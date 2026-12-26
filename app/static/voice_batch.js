'use strict';

// Never persist the script or unfinished selections outside this page. Finished takes and
// exports can be recovered via the workspace even after the process has been restarted.
const batchDrafts = new Map();
const batchSelections = new Map();
const batchState = {
  running: '录制中',
  queued: '排队中',
  cancelled: '已取消',
  error: '需补录',
  done: '已完成',
};
const batchTemplate =
  '编号,角色,版本,台词,类型,用途,候选数,种子,情绪,表演样声,读音,声线保护,对照档,智能候选,分句表演\nintro_01,守夜人,1,准备出发，重新排队。,配音,登场,2,73,,,重=chong2,,,,\nstory_01,讲述者,1,东方渐白。,旁白,旁白,1,91,,,,,,,\n';

function batchRow(row, actions) {
  return `<div class="batchRow">
    <div class="batchWho"><b>${esc(row.character)} · v${row.version}</b>
    <span class="voiceN">${esc(row.line_id)}</span></div>
    <div class="batchWords"><span class="written">${esc(row.prompt)}</span>
      ${row.caption && row.caption !== row.prompt ? '<small class="readAloud">送入模型 · ' + esc(row.caption) + '</small>' : ''}
      <small>${esc(row.scene)}${row.emotion ? ' · ' + esc(row.emotion) : ''}${row.beats ? ' · 分句表演' : row.protection ? ' · ' + esc(bank.protection[row.protection]) : ''}${row.audition ? (row.contrast || row.beats?.some((b) => b.contrast) ? ' · 同种子对照' : ' · 智能') : ''} · ${row.count} 个候选 · 种子 ${row.seed}</small>
      ${
        row.edits?.length
          ? `<div class="editedOptions"><select data-choose-edit="${esc(row.line_id)}" aria-label="${esc(row.line_id)} 选用编辑版">
        ${option('', '另选编辑版 · ' + row.edits.length + ' 条') + row.edits.map((v) => option(v.id, (v.method === 'retake' ? '重录' : '组合') + ' · ' + v.title + ' · ' + v.id.slice(0, 5))).join('')}</select>
        <button data-edit-play class="icon" aria-label="试听已选编辑版">${icon('play')}</button>
        <button data-edit-view class="plain small">查看</button></div>`
          : ''
      }
      ${row.error ? `<span class="error">${esc(row.error)}</span>` : ''}</div>
    ${actions}</div>`;
}

function batchTemplateFields() {
  return `<section id="batchInput">
     <label>批次名称<input type="text" id="batchName" maxlength="60" placeholder="例如，第一章 · 城门"></label>
     <div class="vLine batchTools">
       <label for="batchScript">台词表</label>
       <div class="spacer"></div>
       <button class="plain small" id="batchExample">填入示例</button>
       <button class="plain small" id="batchTemplate">下载模板</button>
       <input type="file" hidden id="batchFile" accept=".csv,.tsv,.jsonl,.txt">
       <button class="soft small" id="batchRead">${icon('import')}选择文件</button>
     </div>
     <textarea rows="7" spellcheck="false" id="batchScript" placeholder="粘贴 CSV、TSV 或 JSONL。支持从表格直接复制。&#10;&#10;编号,角色,台词&#10;intro_01,守夜人,风停了，走吧。"></textarea>
     <p class="hint">必填编号、角色和台词。留空版本时使用最新音色。固定声线可加“表演样声”“声线保护”“对照档”“智能候选”列，分句表演可用 JSONL 的 beats 数组。智能候选填“是”时先录 2 版，按 4 版预留。每批最多 64 行、128 个候选，使用 UTF-8。</p>
     <button class="soft" id="batchPlan">${icon('check')}预检台词</button>
     <div id="batchCheck" role="status"></div>
     <button id="batchStart" class="primary" disabled>${icon('wave')}确认录制</button>
    </section>
    <section id="batchOutputs" hidden>
     <div class="sampleRow"><select id="batchSelect" aria-label="选择台词批次"></select>
       <button id="batchSync" class="soft">${icon('loop')}刷新</button></div>
     <div id="batchInfo" role="status"></div>
     <div id="batchWorkspace" hidden>
       <div id="deliveryHistory" hidden><label>使用已导出选版<select id="deliverySelect"></select></label></div>
       <p class="hint">点击播放试听，点选版本号确定交付的录音。有编辑版时，也可在下拉框选用。每行只导出一条干声。</p>
       <div id="batchAssessment"></div><div id="batchRows"></div>
       <audio id="batchPlayer" preload="none"></audio>
       <div class="sampleRow" id="batchControls">
         <button class="soft" id="batchCancel">停止未完成录制</button>
         <button class="soft" id="batchRetry">${icon('loop')}补录缺失候选</button>
         <button class="primary" id="batchExport">${icon('pack')}导出选版 ZIP</button>
       </div>
       <div id="deliveryResult"></div>
     </div>
    </section>`;
}

function bindBatchPlan(owner, started) {
  const draft = batchDrafts.get(owner) || { name: '', script: '' };
  const input = $('batchScript'),
    name = $('batchName'),
    go = $('batchStart'),
    check = $('batchCheck');
  name.value = draft.name;
  input.value = draft.script;
  let version = 0,
    planned = null;
  const reset = () => {
    batchDrafts.set(owner, { name: name.value, script: input.value });
    version++;
    planned = null;
    go.disabled = true;
    go.textContent = '确认录制';
    check.replaceChildren();
    $('message').textContent = '';
  };
  input.oninput = name.oninput = reset;
  click('batchExample', () => {
    if (input.value.trim() && !confirm('用示例替换当前台词表？')) return;
    if (actor) {
      const quote = (s) => '"' + s.replaceAll('"', '""') + '"';
      input.value = `编号,角色,版本,台词,类型,候选数,种子\nintro_01,${quote(actor.name)},${actor.version},风停了，走吧。,${names[task]},2,73\n`;
    } else input.value = batchTemplate;
    reset();
  });
  click('batchTemplate', () => {
    const a = document.createElement('a');
    a.href = URL.createObjectURL(new Blob(['\ufeff', batchTemplate], { type: 'text/csv;charset=utf-8' }));
    a.download = 'SoundBench-台词模板.csv';
    a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 1000);
  });
  click('batchRead', () => $('batchFile').click());
  $('batchFile').onchange = safe(async (e) => {
    const file = e.target.files[0],
      request = version;
    e.target.value = '';
    if (!file) return;
    if (file.size > 256 * 1024) throw Error('台词表请控制在 256 KiB 内。');
    const value = new TextDecoder('utf-8', { fatal: true }).decode(await file.arrayBuffer());
    if (!input.isConnected || !panel.open || request !== version) return;
    input.value = value;
    if (!name.value.trim()) name.value = file.name.replace(/\.[^.]+$/, '').slice(0, 60);
    reset();
  });
  click('batchPlan', async () => {
    reset();
    const request = version;
    const data = { project: owner, name: name.value.trim() || '批量台词', script: input.value };
    const plan = await api('voice-batches/plan', data);
    if (request !== version || !check.isConnected || !panel.open) return;
    const errors = plan.errors.concat(plan.missing);
    check.innerHTML = `<h3>${plan.rows.length} 行匹配 · ${plan.takes} 个候选${plan.max_takes > plan.takes ? ' · 最多 ' + plan.max_takes + ' 版' : ''}</h3><div id="batchGuideChecks"></div>
      ${errors.map((error) => `<div class="error">${esc(error)}</div>`).join('')}
      ${plan.rows.map((r) => batchRow(r, `<span class="voiceN">${r.model === bank.clone.slug ? '固定声线' : '预设音色'} · ${r.segments} 段</span>`)).join('')}`;
    showGuideChecks($('batchGuideChecks'), plan.guides || []);
    if (plan.ready) {
      planned = { ...data, token: plan.token };
      go.textContent =
        '录制 ' + plan.takes + (plan.max_takes > plan.takes ? '–' + plan.max_takes : '') + ' 个候选';
      go.disabled = false;
    }
    check.scrollIntoView({ block: 'nearest' });
  });
  click('batchStart', async () => {
    if (!planned || go.disabled) return;
    const payload = planned;
    go.disabled = true;
    try {
      const group = await api('voice-batches/start', payload);
      if (go.isConnected && panel.open) await started(group.id);
    } finally {
      if (planned === payload) go.disabled = false;
    }
  });
}

async function openScriptBatch(initial = '') {
  const owner = project,
    query = new URLSearchParams({ project: owner });
  modal(
    '批量台词 · ' + proj(owner),
    `<div class="segments sourceTabs">
    <button id="batchImport">${icon('import')}导入台词</button>
    <button id="batchHistory">${icon('layers')}录制与选版</button></div>` + batchTemplateFields()
  );
  const host = $('batchOutputs'),
    list = $('batchSelect'),
    rows = $('batchRows'),
    info = $('batchInfo');
  const player = $('batchPlayer'),
    receipt = $('deliveryResult'),
    saved = $('deliverySelect');
  let batch,
    polling = 0,
    revision = 0,
    choice,
    playing = '';
  const live = (ticket) =>
    ticket === revision && panel.open && host.isConnected && !host.hidden && owner === project;
  const stop = () => {
    clearTimeout(polling);
    player.pause();
    playing = '';
    revision++;
  };
  panel.addEventListener(
    'close',
    () => {
      stop();
      if (owner === project && batch) loadList(false).catch(report);
    },
    { once: true }
  );
  function tab(history) {
    stop();
    host.hidden = !history;
    rows.scrollTop = 0;
    $('batchInput').hidden = history;
    $('message').textContent = '';
    panel.scrollTop = 0;
    switchVoiceTab(history ? 'batchHistory' : 'batchImport', history ? 'batchImport' : 'batchHistory');
  }
  function paintPlayer() {
    for (const button of rows.querySelectorAll('[data-play]')) {
      const active =
        !!playing && button.dataset.play === playing && !player.paused && !player.src.includes('#t=');
      button.setAttribute('aria-pressed', String(active));
      button.innerHTML = icon(active ? 'pause' : 'play');
    }
  }
  player.onpause = player.onplay = paintPlayer;
  function paintPicks() {
    receipt.replaceChildren();
    for (const b of rows.querySelectorAll('[data-pick]')) {
      b.setAttribute('aria-pressed', String(choice.get(b.dataset.code) === b.dataset.pick));
    }
    for (const field of rows.querySelectorAll('[data-choose-edit]')) {
      const selected = choice.get(field.dataset.chooseEdit);
      field.value = [...field.options].some((o) => o.value === selected) ? selected : '';
      const play = field.parentElement.querySelector('[data-edit-play]');
      play.disabled = field.parentElement.querySelector('[data-edit-view]').disabled = !field.value;
      play.dataset.play = field.value;
      field.classList.toggle('picked', !!field.value);
    }
    paintPlayer();
    saved.value =
      batch.deliveries?.find((r) =>
        batch.rows.every((row) => r.choices[row.line_id] === choice.get(row.line_id))
      )?.id || '';
  }
  function paint(next) {
    batch = next;
    const versions = batch.deliveries || [];
    if (!batchSelections.has(batch.id))
      batchSelections.set(batch.id, new Map(Object.entries(versions[0]?.choices || {})));
    choice = batchSelections.get(batch.id);
    for (const r of batch.rows) {
      if (
        r.ids.length &&
        !r.ids.includes(choice.get(r.line_id)) &&
        !r.edits?.some((v) => v.id === choice.get(r.line_id))
      )
        choice.set(r.line_id, r.ids[0]);
    }
    $('batchWorkspace').hidden = false;
    const done = batch.done === batch.takes && !batch.active;
    const note = batch.active
      ? batch.active + ' 行排队或录制中'
      : done
        ? '全部完成'
        : batch.failed + ' 行需补录';
    info.innerHTML = `<div class="vLine"><b>${batch.lines} 行 · ${batch.done} / ${batch.takes} 个候选</b><span>${note}</span></div>
       <progress max="${batch.takes}" value="${batch.done}"></progress>`;
    $('batchCancel').hidden = !batch.active;
    $('batchRetry').hidden = !batch.failed || !!batch.active;
    $('batchExport').disabled = !done;
    $('deliveryHistory').hidden = !versions.length;
    saved.innerHTML =
      option('', '当前选版 · 尚未导出') +
      versions.map((r) => option(r.id, when(r.created) + ' · ' + r.id.slice(0, 8))).join('');
    rows.innerHTML = batch.rows
      .map((r) => {
        const buttons = r.ids
          .map(
            (uid, i) => `<span class="batchTake">
        <button data-play="${uid}" aria-label="试听 ${esc(r.line_id)} 第 ${i + 1} 版">${icon('play')}</button>
        <button data-pick="${uid}" data-code="${esc(r.line_id)}" aria-label="选用 ${esc(r.line_id)} 第 ${i + 1} 版">${icon('check')}${pad(i + 1)}</button></span>`
          )
          .join('');
        return batchRow(
          r,
          `<div class="takeOptions">${done && r.ids.length > 1 ? '<button class="soft small" data-blind-line="' + esc(r.line_id) + '">盲听</button>' : ''}${buttons}${r.ids.length === r.count ? '' : `<small>${esc(batchState[r.status])}</small>`}</div>`
        );
      })
      .join('');
    for (const field of rows.querySelectorAll('[data-choose-edit]')) {
      field.onchange = () => {
        const row = batch.rows.find((r) => r.line_id === field.dataset.chooseEdit);
        player.pause();
        choice.set(row.line_id, field.value || row.ids[0]);
        paintPicks();
      };
      field.parentElement.querySelector('[data-edit-view]').onclick = safe(async () => {
        player.pause();
        panel.close();
        await loadItem(field.value);
        $('takePanel').scrollIntoView({ block: 'nearest' });
      });
    }
    for (const button of rows.querySelectorAll('[data-blind-line]'))
      button.onclick = safe(async () => {
        const row = batch.rows.find((v) => v.line_id === button.dataset.blindLine);
        player.pause();
        await openBlind(row.ids, (uid) => {
          choice.set(row.line_id, uid);
          paintPicks();
        });
      });
    $('batchAssessment').replaceChildren();
    if (done && batch.rows.some((r) => bank.profiles.some((a) => a.id === r.profile && a.reference)))
      mountAssessment($('batchAssessment'), { project: owner, batch: batch.id }, rows);
    paintPicks();
    paintPlayer();
    if (batch.active) polling = setTimeout(() => refresh().catch(report), 1800);
  }
  rows.onclick = safe(async (e) => {
    const b = e.target.closest('button');
    if (!b) return;
    if (b.dataset.pick) {
      choice.set(b.dataset.code, b.dataset.pick);
      paintPicks();
    } else if (b.dataset.play) {
      const id = b.dataset.play;
      if (playing === id && !player.paused) {
        player.pause();
        return;
      }
      if (playing !== id || player.src.includes('#t=')) {
        player.src = '/api/audio/' + id;
        playing = id;
      }
      await player.play();
    }
  });
  saved.onchange = () => {
    const current = batch.deliveries.find((r) => r.id === saved.value);
    if (current) for (const [code, id] of Object.entries(current.choices)) choice.set(code, id);
    paintPicks();
  };
  async function refresh(action = '') {
    clearTimeout(polling);
    const ticket = ++revision,
      id = list.value;
    if (!id || !live(ticket)) return;
    const next = action
      ? await api('voice-batches/' + action, { project: owner, id })
      : await api('voice-batches/' + encodeURIComponent(id) + '?' + query);
    if (live(ticket)) paint(next);
  }
  async function browse(prefer = '') {
    tab(true);
    const ticket = revision;
    info.textContent = '正在读取台词批次…';
    $('batchWorkspace').hidden = true;
    list.disabled = true;
    const groups = await api('voice-batches?' + query);
    if (!live(ticket)) return;
    list.innerHTML = groups.map((g) => option(g.id, g.name + ' · ' + when(g.created))).join('');
    if (!groups.length) {
      info.innerHTML = '<p id="batchEmpty">本项目暂无批次。导入并预检台词表后即可录制。</p>';
      return;
    }
    list.disabled = false;
    if (prefer) list.value = prefer;
    if (!list.value) {
      info.textContent = '本项目中没有该批次，请重新选择。';
      return;
    }
    await refresh();
  }
  list.onchange = safe(async () => {
    stop();
    $('batchWorkspace').hidden = true;
    rows.scrollTop = 0;
    await refresh();
  });
  click('batchImport', () => tab(false));
  click('batchHistory', () => browse(batch?.id));
  click('batchSync', () => browse(list.value));
  click('batchRetry', () => refresh('retry'));
  click('batchCancel', () => {
    if (confirm('停止这个批次的未完成任务？已保存的录音会保留，可稍后补录。')) return refresh('cancel');
  });
  click('batchExport', async (e) => {
    const ticket = revision,
      button = e.currentTarget;
    button.disabled = true;
    const picks = Object.fromEntries(choice);
    try {
      const output = await api('voice-batches/export', { project: owner, id: batch.id, choices: picks });
      if (!live(ticket)) return;
      if (!batch.deliveries.some((r) => r.id === output.id)) {
        batch.deliveries.unshift(output);
        saved.add(new Option(when(output.created) + ' · ' + output.id.slice(0, 8), output.id), 1);
        $('deliveryHistory').hidden = false;
      }
      paintPicks();
      receipt.innerHTML = `<p>已导出 ${output.lines} 行 · WAV、SRT 和来源清单</p>
       <code>${esc(output.path)}</code><button id="showDelivery" class="soft small">${icon('folder')}在文件夹中显示</button>`;
      click('showDelivery', () => api('reveal', { project: owner, voice_delivery: output.id }));
      receipt.scrollIntoView({ block: 'nearest' });
    } finally {
      if (live(ticket)) button.disabled = false;
    }
  });
  bindBatchPlan(owner, browse);
  if (initial) await browse(initial);
  else tab(false);
}
