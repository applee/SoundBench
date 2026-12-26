'use strict';

// The player always reads the selected immutable WAV. Editing the next take
// must not change playback, cue boundaries or the export target.
function showResult(item) {
  itemRequest++;
  takeAudio.pause();
  stopAt = null;
  result = item;
  if (!item) {
    takeAudio.removeAttribute('src');
    takeAudio.load();
    $('takePanel').innerHTML =
      `<div class="takeEmpty">${icon('wave')}<h3>等待试听</h3><p>生成后可逐段播放，比较不同候选。</p><p>可一并导出整轨、分段 WAV 和字幕。</p></div>`;
    return;
  }
  const s = item.speech,
    p = s.profile;
  const bars = item.peaks
    .map((v, i) => {
      const height = Math.max(1.3, Math.sqrt(v) * 39);
      return `M${i * 4 + 2} ${(41 - height).toFixed(1)}v${(2 * height).toFixed(1)}`;
    })
    .join('');
  const wave = (cls) =>
    `<svg viewBox="0 0 960 82" class="${cls}" preserveAspectRatio="none" aria-hidden="true"><path d="${bars}"/></svg>`;
  const multi = s.segments.length > 1;
  const cues = multi
    ? `<div class="cueList">${s.segments
        .map(
          (cue, index) => `<button class="cue" data-index="${index}" title="播放第 ${index + 1} 段">
    ${icon('play')}<span class="voiceN">${pad(index + 1)}</span><span>${esc(cue.text)}</span>
    <span class="voiceN">${((cue.end_frame - cue.start_frame) / item.sample_rate).toFixed(2)}s</span></button>`
        )
        .join('')}</div>`
    : `<div id="takeText">${esc(item.prompt)}</div>`;
  const library = new URLSearchParams({ item: item.id, project: item.project });
  $('takePanel').innerHTML = `<h3 class="takeName">${esc(item.title)}</h3>
    <p>${esc(p.name)} · v${p.version} · ${esc(s.scene)} · ${p.reference ? '固定 · ' + (s.beats ? '分句表演' : esc(s.emotion)) : esc(s.emotion) + ' · ' + esc(s.pace)}</p>
    <div class="takeControl"><button id="listenToggle" class="primary" aria-label="播放或暂停">${icon('play')}</button>
    <div class="takeRail"><div class="listenWave">${wave('raw')}${wave('played')}<input id="seek" type="range" min="0" max="${item.duration}" value="0" step="0.001" aria-label="播放位置"></div>
     <div class="vLine"><span class="voiceN" id="takeTime">0.00 s</span><span class="voiceN">${item.duration.toFixed(2)} s</span></div>
    </div></div>
    ${cues}
    ${item.caption !== item.prompt ? '<div class="readAloud">送入模型 · ' + esc(item.caption) + '</div>' : ''}
    ${p.reference && (s.beats || s.performance) ? '<div class="takeStrategy">' + (s.beats ? s.beats.map((b, i) => esc(pad(i + 1) + ' · ' + directionLabel(b))).join('<br>') : esc(directionLabel(s))) + '</div>' : ''}
    ${s.screening ? '<p class="guideVerdict ' + (needsListening(s.screening) || s.screening.segments?.some(needsListening) ? 'warn' : '') + '">录制时初筛 · ' + esc(assessmentSummary(s.screening)) + '</p>' : ''}
    <div class="resultTools" id="blindSlot"></div>
    ${
      item.project === project
        ? `<div class="resultTools">
    ${p.reference && item.task === 'voice' && s.beats ? '<button class="soft" id="editTake">' + icon('timeline') + '片段编辑</button>' : ''}
    ${item.duration <= 30 ? '<button class="soft" id="mixTake">' + icon('sliders') + '战场混音</button>' : ''}</div>`
        : ''
    }
    ${p.reference && !s.beats && item.task === 'voice' ? '<p class="hint">使用分句表演录制后，可单段重录和组合。</p>' : ''}
    <div id="editLineage"></div>
    <div id="takeAssessment"></div>
    <div class="voiceActions"><button class="soft" id="useTake">${icon('reuse')}复用</button><button id="bundle" class="soft">${icon('pack')}分段导出</button>
    <div class="spacer"></div><a id="libraryTake" href="/?${esc(library)}">素材详情 ${icon('right')}</a></div>`;
  if (p.reference && item.project === project)
    mountAssessment($('takeAssessment'), { item: item.id, project });
  mountTakeBlind($('blindSlot'), item);
  if (s.edit && item.project === project) showOrigin($('editLineage'), item);
  if ($('editTake')) click('editTake', () => openEdit(item));
  if ($('mixTake')) click('mixTake', () => openVoiceMix(item));
  takeAudio.src = '/api/audio/' + item.id;
  takeAudio.preload = 'metadata';
  click('listenToggle', async () => {
    if (!takeAudio.paused) {
      takeAudio.pause();
      return;
    }
    stopAt = null;
    await takeAudio.play();
  });
  $('seek').oninput = () => {
    stopAt = null;
    takeAudio.currentTime = $('seek').valueAsNumber;
    updatePlayhead();
  };
  document.querySelectorAll('.cueList button').forEach((b) => {
    b.onclick = safe(async () => {
      const cue = s.segments[Number(b.dataset.index)];
      if (!takeAudio.paused && b.classList.contains('playing')) {
        takeAudio.pause();
        return;
      }
      stopAt = cue.end_frame / item.sample_rate;
      takeAudio.currentTime = cue.start_frame / item.sample_rate;
      await takeAudio.play();
    });
  });
  click('useTake', () => reuseTake(item));
  click('bundle', async () => {
    const button = $('bundle');
    button.disabled = true;
    try {
      const r = await api('voices/export', { id: item.id });
      if (result?.id !== item.id) return;
      modal(
        '已导出分段包',
        `<p>整轨 WAV、${r.segments} 段独立 WAV、原文 SRT 和参数清单已打包。字幕时间按每段实际音频边界计算。</p>
        <p class="mono" id="bundlePath">${esc(r.path)}</p><button id="locateBundle" class="primary">${icon('folder')}在访达中显示</button>`
      );
      click('locateBundle', () => api('reveal', { voice: item.id }));
    } finally {
      button.disabled = false;
    }
  });
}
async function reuseTake(item) {
  if (project !== item.project) return loadProject(item.project, item.speech.profile.id, item);
  if (!bank.profiles.some((v) => v.id === item.speech.profile.id))
    throw Error('该录音的音色版本不在当前项目中');
  if (task !== item.task) remember();
  task = item.task;
  drawType();
  chooseActor(item.speech.profile.id);
  updateLinks(item.id);
  const s = item.speech;
  showPerformances(s.performance?.id || '');
  fill({
    script: item.prompt,
    pronunciation: s.pronunciation || '',
    performance: s.performance?.id || '',
    directorData: s.beats ? JSON.stringify(s.beats.map(editableBeat)) : '',
    protection: s.protection || 'natural',
    contrast: s.contrast || '',
    autoMode: 'manual',
    scene: narration() ? bank.scenes[0] : s.scene,
    split: s.split || 'line',
    takeName: item.title.slice(0, 70),
    groupName: item.collection || '',
    direction: s.direction,
    emotion: s.emotion,
    pace: s.pace,
    pauseMs: s.pause_ms,
    takeSeed: item.seed,
    copies: 1,
  });
  schedulePlan();
  following = null;
  jobRequest++;
  clearTimeout(pollTimer);
  $('progressBox').hidden = true;
  $('filterText').value = '';
  $('filterScene').value = '';
  firstRow = 0;
  showResult(item);
  await loadList(false);
  resumeJobs();
  if (activeVoiceModel().revision && item.revision !== activeVoiceModel().revision)
    toast('当前模型修订与原录音不同，请先核对版本。', true);
}
function updatePlayhead() {
  if (!result) return;
  if (stopAt !== null && takeAudio.currentTime >= stopAt) {
    takeAudio.pause();
    takeAudio.currentTime = stopAt;
    stopAt = null;
  }
  const t = takeAudio.currentTime;
  $('seek').value = t;
  $('takeTime').textContent = t.toFixed(2) + ' s';
  document.querySelector('.listenWave .played').style.clipPath =
    'inset(0 ' + (100 - clamp(t / result.duration, 0, 1) * 100) + '% 0 0)';
  const frame = t * result.sample_rate;
  document.querySelectorAll('.cueList button').forEach((b) => {
    const cue = result.speech.segments[Number(b.dataset.index)];
    b.classList.toggle('playing', !takeAudio.paused && frame >= cue.start_frame && frame < cue.end_frame);
  });
}
function paintWhilePlaying() {
  updatePlayhead();
  if (result && !takeAudio.paused) requestAnimationFrame(paintWhilePlaying);
}
function selectRow(uid) {
  document
    .querySelectorAll('#takes button')
    .forEach((b) => b.setAttribute('aria-pressed', String(b.dataset.sound === uid)));
}
async function loadItem(uid) {
  const serial = ++itemRequest;
  const item = await api('items/' + uid + '?' + new URLSearchParams({ project }));
  if (itemRequest !== serial) return;
  showResult(item);
  selectRow(item.id);
}
async function loadList(pick = false, prefer = '') {
  const serial = ++listRequest;
  const filter = $('historyFilter').value;
  const query = new URLSearchParams({
    project,
    usage: task,
    q: $('filterText').value.trim(),
    limit: perPage,
    offset: firstRow,
  });
  if (actor && filter === 'actor') query.set('character', actor.name);
  if (actor && filter === 'version') query.set('profile', actor.id);
  if (!narration() && $('filterScene').value) query.set('scene', $('filterScene').value);
  const page = await api('items?' + query);
  if (serial !== listRequest) return;
  $('takeCount').textContent = page.total + ' 条';
  $('takeHeading').textContent = actor && filter !== 'project' ? actor.name + '的录音' : '最近录音';
  $('takes').innerHTML =
    page.items
      .map((row) => {
        const s = row.speech,
          p = s.profile;
        return `<button data-sound="${row.id}">${icon('wave')}<span class="rowLabels"><b>${esc(row.title)}</b>
    <small>${esc(p.name)} · v${p.version} · ${esc(s.scene)} · ${when(row.created)}</small></span>
    <span class="voiceN">${row.duration.toFixed(2)}s</span></button>`;
      })
      .join('') || '<p class="noTakes">当前范围暂无录音</p>';
  $('pages').hidden = page.total <= perPage;
  $('priorPage').disabled = !firstRow;
  $('nextPage').disabled = firstRow + perPage >= page.total;
  $('pageLabel').textContent = Math.floor(firstRow / perPage) + 1 + ' / ' + Math.ceil(page.total / perPage);
  if (pick) {
    if (prefer || page.items.length) await loadItem(prefer || page.items[0].id);
    else showResult(null);
  } else selectRow(result?.id);
}
function initTakes() {
  takeAudio.onplay = () => {
    if (result) {
      $('listenToggle').innerHTML = icon('pause');
      paintWhilePlaying();
    }
  };
  takeAudio.onpause = () => {
    if (result) {
      $('listenToggle').innerHTML = icon('play');
      updatePlayhead();
    }
  };
  // Background tabs can suspend animation frames while audio keeps playing.
  takeAudio.ontimeupdate = updatePlayhead;
  takeAudio.onended = updatePlayhead;
  takeAudio.onerror = () => {
    if (result) toast('录音无法读取，请检查数据盘', true);
  };
  $('takes').onclick = safe(async (e) => {
    const row = e.target.closest('[data-sound]');
    if (!row) return;
    await loadItem(row.dataset.sound);
  });
  for (const id of ['historyFilter', 'filterScene'])
    $(id).onchange = safe(() => {
      firstRow = 0;
      return loadList(true);
    });
  $('filterText').oninput = () => {
    clearTimeout(filterTimer);
    filterTimer = setTimeout(
      safe(() => {
        firstRow = 0;
        return loadList(true);
      }),
      200
    );
  };
  click('priorPage', () => {
    firstRow = Math.max(0, firstRow - perPage);
    return loadList(true);
  });
  click('nextPage', () => {
    firstRow += perPage;
    return loadList(true);
  });
}
