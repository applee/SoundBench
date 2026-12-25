'use strict';

// Level-match the voiced frames of the entire comparison, preserving the
// dynamics within each performance. The immutable WAVs are never rewritten.
function blindLevel(buffer) {
  const data = buffer.getChannelData(0),
    n = Math.round(buffer.sampleRate * 0.02);
  let peak = 0,
    max = 0;
  const energies = [];
  for (let i = 0; i < data.length; i += n) {
    let sum = 0,
      end = Math.min(i + n, data.length);
    for (let j = i; j < end; j++) {
      sum += data[j] * data[j];
      peak = Math.max(peak, Math.abs(data[j]));
    }
    const energy = sum / (end - i);
    energies.push(energy);
    max = Math.max(max, energy);
  }
  const active = energies.filter((e) => e > max * 0.001);
  if (!active.length) throw Error('候选中有静音，请先检查原声');
  return { peak, rms: Math.sqrt(active.reduce((a, b) => a + b, 0) / active.length) };
}

async function mountTakeBlind(slot, item) {
  if (!item.batch || item.project !== project || item.task !== 'voice') return;
  try {
    const query = new URLSearchParams({ project });
    let ids;
    if (item.voice_batch) {
      const batch = await api('voice-batches/' + encodeURIComponent(item.voice_batch.id) + '?' + query);
      ids = batch.rows.find((row) => row.ids.includes(item.id))?.ids;
    } else {
      const job = await api('jobs/' + encodeURIComponent(item.batch));
      ids = job.audition_ids || job.ids;
    }
    if (!slot.isConnected || !ids?.includes(item.id) || ids.length < 2) return;
    slot.innerHTML =
      '<button class="soft small" id="blindTake">' + icon('wave') + '盲听 ' + ids.length + ' 版</button>';
    click('blindTake', () => openBlind(ids, (uid) => loadItem(uid), true));
  } catch {
    /* History imported without a job can still be played and exported. */
  }
}

async function openBlind(ids, pick, inspect = false) {
  const dlg = $('blindDialog');
  if (dlg.open || ids.length < 2 || ids.length > 4) return;
  const owner = project;
  const ctx = new AudioContext();
  const token = Symbol();
  dlg.ticket = token;
  const live = () => dlg.ticket === token && dlg.open && owner === project;
  const haltOther = () => document.querySelectorAll('audio').forEach((el) => el.pause());
  haltOther();
  let playing = null,
    activeButton = null;
  function stop() {
    if (playing) {
      playing.onended = null;
      playing.stop();
      playing.disconnect();
      playing = null;
    }
    if (activeButton) {
      activeButton.setAttribute('aria-pressed', 'false');
      activeButton = null;
    }
  }
  dlg.innerHTML = `<div class="modalHeading"><h2 id="blindTitle">盲听选版</h2>
 <button class="icon" id="blindClose" aria-label="关闭盲听">${icon('close')}</button></div>
 <div id="blindBody"><p role="status">正在本机匹配试听音量…</p></div>`;
  dlg.onclose = () => {
    stop();
    ctx.close();
    dlg.replaceChildren();
  };
  dlg.showModal();
  $('blindClose').onclick = () => dlg.close();
  try {
    await ctx.resume();
    const items = await Promise.all(ids.map((uid) => api('items/' + encodeURIComponent(uid))));
    if (!live()) return;
    const first = items[0],
      profile = first.speech.profile;
    if (
      items.some(
        (it) => it.project !== owner || it.speech.profile.id !== profile.id || it.prompt !== first.prompt
      )
    )
      throw Error('请比较同一角色版本和同一台词的候选');
    const load = async (url) => {
      const bytes = await (await api(url, null, true)).arrayBuffer();
      const buffer = await ctx.decodeAudioData(bytes);
      return { buffer, ...blindLevel(buffer) };
    };
    const clips = await Promise.all(
      items.map(async (item, i) => ({ item, i, ...(await load('audio/' + encodeURIComponent(item.id))) }))
    );
    const ref = profile.reference
      ? await load(
          'voices/reference/' +
            encodeURIComponent(profile.reference.id) +
            '?' +
            new URLSearchParams({ project: owner })
        )
      : null;
    if (!live()) return;
    const target = Math.min(0.08, ...[...clips, ref].filter(Boolean).map((c) => (0.94 * c.rms) / c.peak));
    function play(btn, clip, cue) {
      const pause = btn === activeButton;
      stop();
      if (pause) return;
      const audio = ctx.createBufferSource(),
        gain = ctx.createGain();
      gain.gain.value = target / clip.rms;
      audio.buffer = clip.buffer;
      audio.connect(gain);
      gain.connect(ctx.destination);
      playing = audio;
      activeButton = btn;
      btn.setAttribute('aria-pressed', 'true');
      audio.onended = () => {
        if (playing === audio) {
          playing = null;
          audio.disconnect();
          btn.setAttribute('aria-pressed', 'false');
          activeButton = null;
        }
      };
      if (cue)
        audio.start(
          0,
          cue.start_frame / clip.item.sample_rate,
          (cue.end_frame - cue.start_frame) / clip.item.sample_rate
        );
      else audio.start();
    }
    const ratings = ['像本人', '表演到位', '咬字清楚'];
    const body = $('blindBody');
    body.innerHTML = `<div class="vLine"><b>${esc(profile.name)} · v${profile.version}</b>
    ${ref ? '<button id="blindReference" class="soft small" aria-pressed="false">试听原始样声</button>' : ''}</div>
    <p class="blindPrompt">${esc(first.prompt)}</p>
    <p class="hint">已打乱顺序，按有效语音匹配音量。1 分最低，5 分最高，可跳过评分。揭晓后才能选版。</p>
    <div id="blindList"></div>
    <div class="blindFooter"><button class="soft" id="reshuffle">清分重听</button>
    <button class="primary" id="blindReveal">揭晓版本</button><button id="blindExport" class="soft" hidden>保存听评记录</button></div>
    <p class="hint">全部打分后显示三项总分，揭晓后可下载记录。关闭或重听会清空评分。${inspect ? '查看版本不会改选批次。' : '选用后请导出批次，保存本次选版。'}</p>`;
    if (ref) $('blindReference').onclick = (e) => play(e.currentTarget, ref);
    function shuffle() {
      stop();
      for (const clip of clips) clip.ratings = [null, null, null];
      for (let i = clips.length - 1; i > 0; i--) {
        const j = Math.floor(Math.random() * (i + 1));
        [clips[i], clips[j]] = [clips[j], clips[i]];
      }
      $('blindList').innerHTML = clips
        .map(({ item }, i) => {
          const letter = 'ABCD'[i],
            parts = item.speech.segments;
          return `<section class="blindClip"><div class="blindButtons">
      <button class="soft" data-listen aria-pressed="false">${icon('play')} ${letter} · 整句</button>
      ${parts.length > 1 ? parts.map((_, n) => '<button class="plain small" data-cue="' + n + '" aria-pressed="false">第 ' + (n + 1) + ' 段</button>').join('') : ''}</div>
      <div class="blindRates">${ratings.map((label) => `<label>${label}<select data-rating aria-label="${letter} ${label}"><option value="">未评</option>${[1, 2, 3, 4, 5].map((n) => option(n, n + ' 分')).join('')}</select></label>`).join('')}</div>
      <div class="blindAnswer" hidden></div></section>`;
        })
        .join('');
      [...$('blindList').children].forEach((card, i) => {
        const clip = clips[i];
        card.querySelector('[data-listen]').onclick = (e) => play(e.currentTarget, clip);
        card
          .querySelectorAll('[data-cue]')
          .forEach(
            (btn) => (btn.onclick = () => play(btn, clip, clip.item.speech.segments[Number(btn.dataset.cue)]))
          );
        card.querySelectorAll('[data-rating]').forEach((select, index) => {
          select.value = clip.ratings?.[index] || '';
          select.onchange = () => {
            clip.ratings ??= [null, null, null];
            clip.ratings[index] = select.value ? Number(select.value) : null;
          };
        });
      });
      $('blindReveal').hidden = false;
      $('blindExport').hidden = true;
    }
    shuffle();
    $('reshuffle').onclick = shuffle;
    $('blindReveal').onclick = () => {
      const complete = clips.every((clip) => clip.ratings.every((n) => n !== null));
      const totals = clips.map((clip) => clip.ratings.reduce((sum, n) => sum + n, 0));
      const best = Math.max(...totals);
      const leaders = totals.filter((n) => n === best).length;
      [...$('blindList').children].forEach((card, i) => {
        const { item, i: version } = clips[i],
          meta = item.speech;
        const box = card.querySelector('.blindAnswer');
        for (const select of card.querySelectorAll('select')) select.disabled = true;
        const score = complete
          ? '<b>' +
            (totals[i] === best ? (leaders > 1 ? '并列最高' : '本轮最高') + ' · ' : '') +
            totals[i] +
            ' / 15 分</b><br>'
          : '';
        const label = (meta.beats || [meta])
          .map((s) => (s.performance ? directionLabel(s) : s.emotion || '原声'))
          .join(' → ');
        const verdict = meta.screening;
        box.hidden = false;
        box.innerHTML = `<div>${score}第 ${version + 1} 版 · 种子 ${item.seed}<br>${esc(label)}
     ${verdict ? '<br>' + esc(assessmentSummary(verdict)) : ''}</div>
     <button class="soft small">${inspect ? '查看这版' : '选用这版'}</button>`;
        box.querySelector('button').onclick = safe(async () => {
          if (!live()) return;
          dlg.close();
          await pick(item.id);
        });
      });
      $('blindReveal').hidden = true;
      $('blindExport').hidden = false;
    };
    $('blindExport').onclick = () => {
      const rows = clips.map((c, i) => ({
        letter: 'ABCD'[i],
        id: c.item.id,
        sha256: c.item.sha256,
        seed: c.item.seed,
        ratings: Object.fromEntries(ratings.map((k, j) => [k, c.ratings?.[j] ?? null])),
      }));
      const link = document.createElement('a');
      link.href = URL.createObjectURL(
        new Blob([JSON.stringify({ profile: profile.id, rows }, null, 2)], { type: 'application/json' })
      );
      link.download = 'SoundBench-盲听-' + first.id + '.json';
      link.click();
      setTimeout(() => URL.revokeObjectURL(link.href), 1000);
    };
  } catch (e) {
    if (live()) $('blindBody').textContent = e.message;
  }
}
