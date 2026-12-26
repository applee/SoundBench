'use strict';

// A new recording is always independent of its sources. Reveal the original
// verdicts alongside, never carry those verdicts over to a new assembly.
function showOrigin(host, item) {
  const edit = item.speech.edit,
    composed = edit.method === 'compose';
  const parts = composed ? edit.parts : item.speech.segments.map(() => ({ source: edit.base, cuts: [] }));
  const ids = [...new Set(parts.map((p) => p.source.id))];
  host.innerHTML = `<div class="originBox"><div class="vLine"><b>${composed ? '组合版' : '第 ' + edit.part + ' 段重录'}</b>
    <button class="plain small" id="restoreTake">返回原版</button></div>
    <details><summary>查看来源与原段初筛</summary>
    <div id="sourceParts"></div><p class="hint">下方评估针对本版。停顿变化也会影响结果，过短的片段请复听。</p></details></div>`;
  click('restoreTake', () => loadItem(edit.base.id));
  const rows = host.querySelector('#sourceParts');
  const owner = item.project;
  for (const id of ids) {
    const indices = parts.flatMap((p, i) => (p.source.id === id ? [i] : []));
    const group = document.createElement('div');
    group.className = 'originRow';
    rows.append(group);
    const open = document.createElement('button');
    open.className = 'plain small';
    open.textContent = '来源 ' + id.slice(0, 6);
    open.onclick = safe(() => loadItem(id));
    group.append(open);
    const detail = document.createElement('div');
    group.append(detail);
    (async () => {
      const original = await api('items/' + id);
      if (!group.isConnected) return;
      open.textContent = original.title + ' · ' + id.slice(0, 6);
      const score =
        original.speech.screening ||
        (await api('voices/assess', { project: owner, item: id, saved: true })).report?.rows[0];
      detail.innerHTML = indices
        .map((i) => {
          const source = original.speech.segments[i],
            removed = parts[i].cuts.reduce((a, c) => a + c.remove_ms, 0);
          const verdict = score?.segments?.[i];
          return `<small>${pad(i + 1)} · ${!composed ? (edit.part === i + 1 ? '已重录' : '已锁定') : removed ? '缩短 ' + removed + ' ms' : '沿用'} · 种子 ${source.seed} · ${verdict ? esc(assessmentSummary(verdict)) : '暂无原段评估'}</small>`;
        })
        .join('');
    })().catch(() => {
      detail.textContent = '来源评估暂不可用';
    });
  }
}

function workshop(dlg, item, content) {
  if (dlg.open) return;
  document.querySelectorAll('audio').forEach((a) => a.pause());
  dlg.dispose?.();
  const token = Symbol();
  dlg.token = token;
  dlg.innerHTML = content + '<div class="workError" role="alert" hidden></div>';
  const error = dlg.querySelector('.workError');
  const live = () => dlg.open && dlg.token === token && item.project === project;
  const run =
    (fn) =>
    async (...args) => {
      if (!live()) return;
      error.hidden = true;
      try {
        return await fn(...args);
      } catch (e) {
        if (!live() || e.name === 'AbortError') return;
        error.textContent = e.message;
        error.hidden = false;
      }
    };
  const cleanup = [];
  dlg.dispose = () => {
    if (dlg.token !== token) return;
    dlg.token = dlg.dispose = null;
    for (const fn of cleanup) fn();
    dlg.replaceChildren();
  };
  dlg.onclose = () => {
    if (!dlg.open) dlg.dispose?.();
  };
  dlg.showModal();
  dlg.scrollTop = 0;
  dlg.querySelector('[data-close]').onclick = () => dlg.close();
  return { live, run, cleanup };
}

function quietWave(segment) {
  const bars = segment.peaks
    .map(
      (n, i) =>
        `M${4 * i + 2} 39v${(-35 * Math.sqrt(n) - 1).toFixed(1)}M${4 * i + 2} 39v${(35 * Math.sqrt(n) + 1).toFixed(1)}`
    )
    .join('');
  const w = segment.peaks.length * 4;
  const marks = segment.pauses
    .map(
      (p) =>
        `<rect x="${(p.start_frame / segment.frames) * w}" width="${((p.end_frame - p.start_frame) / segment.frames) * w}" y="0" height="78"/>`
    )
    .join('');
  return `<svg class="quietWave" role="img" aria-label="原片段波形，标出 ${segment.pauses.length} 处近静音" viewBox="0 0 ${w} 78" preserveAspectRatio="none">${marks}<path d="${bars}"/></svg>`;
}

async function openEdit(item) {
  const dlg = $('editDialog');
  if (dlg.open) return;
  const { live, run, cleanup } = workshop(
    dlg,
    item,
    `
   <div class="modalHeading"><h2 id="editTitle">片段编辑</h2><button data-close class="icon" aria-label="关闭编辑">${icon('close')}</button></div>
   <p class="workIntro"><b>${esc(item.speech.profile.name)} · v${item.speech.profile.version}</b>　${esc(item.prompt)}</p>
   <div class="workHint">可换用相同台词与音色版本的片段。橙色区域为近静音，每侧至少保留 50 ms。请试听确认气口与字头。</div>
   <div id="compCards"><p role="status">正在读取同句录音…</p></div>
   <details id="compareChoices" hidden><summary>跨版本盲听</summary><div id="compareList"></div><button id="compareParts" class="soft small">盲听所选版本</button></details>
   <div class="workBottom">
     <div class="workPlay"><button class="soft" id="previewComp" disabled>${icon('play')}试听组合</button><audio id="compAudio" controls preload="metadata"></audio><span id="compLength" class="voiceN"></span></div>
     <div class="workRow"><input type="text" id="compTitle" maxlength="80" placeholder="新版本名称（可选）" aria-label="组合版本名称">
     <button id="resetComp" class="plain small" disabled>还原编辑</button><button class="primary" id="saveComp" disabled>${icon('save')}另存组合</button></div>
   </div>`
  );
  const owner = item.project,
    uid = item.id;
  const request = { id: uid, project: owner };
  const player = $('compAudio');
  const cache = new Map();
  let base,
    parts = [],
    timer,
    url,
    ticket = 0,
    saving = false;
  const cards = $('compCards');
  const original = item.speech.beats;
  const get = async (id) => {
    if (!cache.has(id)) cache.set(id, await api('voices/editor', { id, project: owner }));
    return cache.get(id);
  };
  function clear() {
    ++ticket;
    clearTimeout(timer);
    player.pause();
    player.removeAttribute('src');
    player.load();
    if (url) URL.revokeObjectURL(url);
    url = null;
  }
  cleanup.push(clear);
  function sourceFor(i) {
    return cache.get(parts[i].source).segments[i];
  }
  function duration(i) {
    return sourceFor(i).frames / item.sample_rate - parts[i].cuts.reduce((a, c) => a + c.remove_ms, 0) / 1000;
  }
  function edited() {
    return parts.some((p, i) => p.source !== uid || p.pause_ms !== original[i].pause_ms || p.cuts.length);
  }
  const ready = () =>
    !saving &&
    parts.length &&
    !cards.querySelector('[aria-busy=true]') &&
    parts.every((p) => Number.isInteger(p.pause_ms) && p.pause_ms >= 0 && p.pause_ms <= 3000);
  async function preview(play = false) {
    if (!ready()) return;
    if (!url) {
      clearTimeout(timer);
      const seq = ++ticket;
      const blob = await api('voices/compose/preview', { ...request, parts }, true);
      if (!live() || seq !== ticket) return;
      player.src = url = URL.createObjectURL(blob);
    }
    if (play) {
      ++ticket;
      player.currentTime = 0;
      await player.play();
    }
  }
  function sync() {
    clear();
    const changed = edited(),
      valid = ready();
    $('resetComp').disabled = saving || !changed;
    $('saveComp').disabled = !valid || !changed;
    $('previewComp').disabled = !valid;
    cards.querySelectorAll('[data-record]').forEach((btn) => {
      btn.disabled = !!(changed || !valid || following || !bank.clone?.available);
    });
    cards
      .querySelectorAll('[data-lock-note]')
      .forEach(
        (v) =>
          (v.textContent = changed
            ? '重录前请先另存或还原编辑。'
            : !bank.clone?.available
              ? '请先安装固定声线模型。'
              : following
                ? '请等待当前录音结束。'
                : '只重录本段，其他片段原样保留。')
      );
    if (!valid) return;
    const total = parts.reduce((n, v, i) => n + duration(i) + v.pause_ms / 1000, 0);
    $('compLength').textContent = total.toFixed(3) + ' s';
    timer = setTimeout(
      run(() => preview()),
      260
    );
  }
  const label = (c, i) => {
    const beat = c.beats[i];
    return (
      (c.id === uid ? '当前 · ' : '') +
      c.title +
      ' · ' +
      beat.emotion +
      (beat.emotion !== '原声' ? ' · ' + bank.protection[beat.protection] : '') +
      ' · ' +
      (c.seed ?? '组合') +
      ' · ' +
      c.id.slice(0, 5)
    );
  };
  function drawWave(card, i) {
    const p = parts[i],
      segment = sourceFor(i),
      slot = card.querySelector('[data-wave]');
    card.dataset.loaded = p.source;
    slot.innerHTML =
      quietWave(segment) +
      `<div class="waveLegend"><span>原段 ${(segment.frames / item.sample_rate).toFixed(3)} s　·　种子 ${segment.seed}</span><b data-new-time></b></div>` +
      (segment.pauses
        .map(
          (t) => `<label class="pauseSlider">
      <span>${(t.start_frame / item.sample_rate).toFixed(2)} s 处 · ${t.duration_ms} ms</span>
      <input type="range" data-cut="${t.index}" min="0" max="${t.max_ms}" value="0" step="1" aria-label="第 ${i + 1} 段第 ${t.index + 1} 处缩短毫秒">
      <output>保留 ${t.duration_ms} ms</output>
      <button type="button" class="plain small" data-undo aria-label="还原停顿 ${t.index + 1}">还原</button></label>`
        )
        .join('') || '<div class="workHint">没有检测到适合缩短的静音。</div>');
    const cuts = [...slot.querySelectorAll('[data-cut]')];
    const showTime = () => {
      slot.querySelector('[data-new-time]').textContent = '编辑后 ' + duration(i).toFixed(3) + ' s';
    };
    cuts.forEach((slider, index) => {
      const range = segment.pauses[index];
      slider.oninput = () => {
        const value = slider.valueAsNumber;
        slider.style.setProperty('--pct', (value / range.max_ms) * 100 + '%');
        slider.nextElementSibling.textContent = '保留 ' + (range.duration_ms - value) + ' ms';
        p.cuts = cuts.map((el, n) => ({ index: n, remove_ms: el.valueAsNumber })).filter((c) => c.remove_ms);
        showTime();
        sync();
      };
      slider.parentNode.querySelector('button').onclick = (e) => {
        e.preventDefault();
        slider.value = 0;
        slider.oninput();
      };
    });
    showTime();
  }
  function drawCards() {
    parts = original.map((b) => ({ source: uid, pause_ms: b.pause_ms, cuts: [] }));
    const leads = bank.performances.filter((g) => g.profile === item.speech.profile.id);
    cards.innerHTML = original
      .map(
        (b, i) => `<section data-segment="${i}" class="segmentCard">
      <div class="vLine"><b class="beatLine"><span>${pad(i + 1)}</span>${esc(b.text)}</b><button class="soft small" data-solo>${icon('play')}单听此段</button></div>
      <div class="workRow"><label>片段来源<select data-source>${base.candidates.map((c) => option(c.id, label(c, i))).join('')}</select></label>
      ${i < original.length - 1 ? `<label>段后停顿 · ms<input type="number" min="0" max="3000" step="1" value="${b.pause_ms}" data-gap></label>` : ''}</div>
      <div data-wave></div>
      <details class="pickup"><summary>只重录第 ${i + 1} 段</summary>
      <div class="pickControls"><label>表演样声<select data-guide>${option('', '随原样声') + leads.map((g) => option(g.id, g.label + ' · ' + g.id.slice(0, 5))).join('')}</select></label>
       <label>首选档<select data-primary>${strategyChoices()}</select></label>
       <label>同种子对照档<select data-other>${strategyChoices(true)}</select></label>
       <label>重音词<input type="text" data-stress maxlength="32" value="${esc(b.stress)}" placeholder="留空不加重音"></label>
       <label>起始种子<input type="number" min="0" max="4294967295" step="1" value="${(item.speech.segments[i].seed - i * 0x9e3779b9) >>> 0}" data-seed></label></div>
       <div class="vLine"><small data-lock-note></small><button class="soft small" data-record>重录</button></div>
      </details>
      </section>`
      )
      .join('');
    [...cards.children].forEach((card, i) => {
      const el = (key) => card.querySelector('[data-' + key + ']');
      const source = el('source'),
        gap = el('gap'),
        lead = el('guide'),
        mode = el('primary'),
        other = el('other'),
        record = el('record');
      source.value = uid;
      drawWave(card, i);
      source.onchange = run(async () => {
        const next = source.value;
        card.setAttribute('aria-busy', 'true');
        source.disabled = true;
        el('wave').inert = true;
        sync();
        try {
          await get(next);
          if (!live() || !card.isConnected) return;
          parts[i].source = next;
          parts[i].cuts = [];
          drawWave(card, i);
        } finally {
          if (card.isConnected) {
            card.removeAttribute('aria-busy');
            source.value = parts[i].source;
            source.disabled = false;
            el('wave').inert = false;
            if (live()) sync();
          }
        }
      });
      if (gap)
        gap.oninput = () => {
          parts[i].pause_ms = gap.valueAsNumber;
          sync();
        };
      el('solo').onclick = run(async () => {
        if (!ready()) return;
        const part = parts[i];
        await preview();
        if (!live() || !url || part !== parts[i]) return;
        const start = parts.slice(0, i).reduce((n, p, j) => n + duration(j) + p.pause_ms / 1000, 0);
        const end = start + duration(i),
          seq = ++ticket;
        player.currentTime = start;
        await player.play();
        const tick = () => {
          if (!live() || !card.isConnected || ticket !== seq || player.paused) return;
          if (player.currentTime >= end) player.pause();
          else requestAnimationFrame(tick);
        };
        tick();
      });
      lead.value = original[i].performance?.id || '';
      mode.value = original[i].protection;
      other.value = original[i].contrast || '';
      const pair = () => {
        syncStrategies(mode, other, !!lead.value);
        record.textContent = other.value ? '重录 2–4 版' : '重录 1 版';
      };
      lead.oninput = mode.oninput = other.oninput = pair;
      pair();
      record.onclick = run(async () => {
        if (!ready() || edited() || record.disabled) return;
        const seed = el('seed');
        if (seed.value === '' || !seed.reportValidity()) throw Error('请指定整数种子');
        const payload = {
          ...request,
          part: i + 1,
          seed: seed.valueAsNumber,
          performance: lead.value,
          protection: mode.value,
          stress: el('stress').value.trim(),
          ...(other.value ? { contrast: other.value } : {}),
        };
        saving = true;
        sync();
        try {
          const job = await api('voices/retake', payload);
          state.jobs.unshift(job);
          if (live()) dlg.close();
          if (project === job.project && task === job.task && !following) follow(job);
          else toast('已提交第 ' + (i + 1) + ' 段重录');
        } finally {
          saving = false;
          if (live()) sync();
        }
      });
    });
    sync();
  }
  await run(async () => {
    base = await get(uid);
    if (!live()) return;
    drawCards();
    $('previewComp').onclick = run(() => preview(true));
    $('resetComp').onclick = run(drawCards);
    $('saveComp').onclick = run(async () => {
      if (!ready() || !edited()) return;
      saving = true;
      sync();
      cards.inert = true;
      try {
        const version = await api('voices/compose', {
          ...request,
          parts,
          title: $('compTitle').value.trim(),
        });
        if (!live()) return;
        dlg.close();
        $('filterText').value = $('filterScene').value = '';
        firstRow = 0;
        await loadList(true, version.id);
        toast('组合已另存，可从来源返回原版。');
      } finally {
        cards.inert = false;
        saving = false;
        if (live()) sync();
      }
    });
    if (base.candidates.length > 1) {
      $('compareChoices').hidden = false;
      $('compareList').innerHTML = base.candidates
        .map(
          (c) =>
            `<label><input type="checkbox" value="${c.id}" ${c.id === uid ? 'checked' : ''}>${esc(label(c, original.length - 1))}</label>`
        )
        .join('');
      $('compareParts').onclick = run(() => {
        const ids = [...$('compareList').querySelectorAll('input:checked')].map((v) => v.value);
        if (ids.length < 2 || ids.length > 4) throw Error('请选择 2 至 4 条录音进行盲听。');
        clear();
        return openBlind(
          ids,
          async (id) => {
            dlg.close();
            await loadItem(id);
          },
          true
        );
      });
    }
  })();
}
