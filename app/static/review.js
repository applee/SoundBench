'use strict';
async function reviewDesk(project) {
  let reels = await api(address('api/reviews', { project }).slice(5));
  let active,
    clip,
    video,
    track = -1,
    clockId,
    audioCtx,
    gainNode,
    bank = [],
    playing,
    relative = 0,
    epoch = 0,
    frame = 0,
    marked = 0,
    blind = false,
    order = [],
    lastTick = 0;
  const choices = ['未审核', '已通过', '需调整'];
  const verdict = { approved: choices[1], pending: choices[0], revise: choices[2], note: '备注' };
  let filter = '';
  const filtered = () => reels.filter((x) => !filter || x.status === filter);
  const header =
    () => `<div class="deskTitle"><h1>视频复听</h1><span class="badge" id="reelCount">${reels.length} 段</span>
 <span class="spacer"></span>
 <select id="reelProject" aria-label="项目">${option('*', '全部项目') + selectOptions(project)}</select>
 <select id="reelFilter" aria-label="审核状态">${option('', '全部状态') + ['pending', 'approved', 'revise'].map((k) => option(k, verdict[k])).join('')}</select>
 <button id="addReel" class="soft">${icon('plus')}导入片段</button></div>`;
  function headLinks() {
    $('reelProject').value = project ?? '*';
    $('reelFilter').value = filter;
    $('reelProject').onchange = (e) => {
      location.href = address('review', { project: e.target.value === '*' ? undefined : e.target.value });
    };
    $('reelFilter').onchange = safe(async (e) => {
      filter = e.target.value;
      if (!filtered().length) {
        filter = '';
        $('reelFilter').value = '';
        toast('没有符合此状态的片段');
        return;
      }
      await show(filtered()[0]);
    });
    click('addReel', upload);
  }
  function upload() {
    video?.pause();
    modal(
      '导入复听片段',
      `<p class="sub">选择视频和可选的同步 WAV，每条音轨从画面第 0 秒开始。请输入事件清单已有的片段编号，即可关联声音。</p>
    <div class="uploadForm">
    <label>项目<select id="videoProject">${selectOptions(project ?? clip?.project ?? state.projects[0])}</select></label>
    <label>片段编号<input id="reelKey" type="text" maxlength="120" placeholder="scene01"></label>
    <label>显示名称<input id="reelTitle" maxlength="120" type="text" placeholder="省略时用片段编号"></label>
    ${numberField('fps', '时间轴帧率', 30, 1, 240, 0.001)}
    <label class="full">视频 · MP4 或 WebM，最多 1 GiB<input id="videoFile" type="file" accept=".mp4,.webm"></label>
    <label class="full">对照音轨 · 最多 6 个 WAV<input id="trackFiles" type="file" accept=".wav" multiple></label>
    <button id="uploadReel" class="primary full">复制到工作区</button></div>`
    );
    click('uploadReel', () =>
      working('uploadReel', async () => {
        const file = $('videoFile').files[0],
          wavs = Array.from($('trackFiles').files);
        if (!file || !$('reelKey').value.trim()) throw Error('请填写片段编号并选择视频');
        if (file.size > 1024 ** 3 || wavs.length > 6 || wavs.some((f) => f.size > 128 * 1024 ** 2))
          throw Error('文件大小或数量超出范围');
        const meta = {
          project: $('videoProject').value,
          clip: $('reelKey').value.trim(),
          title: $('reelTitle').value,
          ext: file.name.split('.').at(-1).toLowerCase(),
          fps: val('fps'),
          video_size: file.size,
          tracks: wavs.map((f) => ({ label: f.name.replace(/\.wav$/i, ''), size: f.size })),
        };
        const head = new TextEncoder().encode(JSON.stringify(meta)),
          size = new ArrayBuffer(4);
        new DataView(size).setUint32(0, head.length);
        const added = await api(
          'reviews',
          new Blob([size, head, file, ...wavs], { type: 'application/octet-stream' })
        );
        location.href = address('review', { project: added.project, clip: added.clip });
      })
    );
  }
  function halt() {
    epoch++;
    if (playing) {
      try {
        playing.stop();
      } catch {}
      playing.disconnect();
      playing = null;
    }
  }
  const clampTime = (x) =>
    clamp(
      x,
      0,
      video.duration ||
        Math.max(0.01, ...clip.tracks.map((r) => r.duration), ...clip.events.map((e) => e.time))
    );
  function context() {
    if (!audioCtx) {
      audioCtx = new AudioContext({ latencyHint: 'interactive' });
      gainNode = audioCtx.createGain();
      gainNode.gain.value = Number($('videoVolume').value);
      gainNode.connect(audioCtx.destination);
    }
    if (audioCtx.state === 'suspended') return audioCtx.resume();
  }
  async function buffer(n) {
    context();
    if (!bank[n])
      bank[n] = fetch('/api/reviews/' + clip.id + '/' + n)
        .then((r) => {
          if (!r.ok) throw Error('音轨读取失败');
          return r.arrayBuffer();
        })
        .then((b) => audioCtx.decodeAudioData(b));
    return bank[n];
  }
  async function sync() {
    halt();
    const id = epoch;
    if (!video || video.paused || video.ended || video.seeking || video.readyState < 3 || track < 0) return;
    await context();
    const src = await buffer(track);
    if (id !== epoch || video.paused || video.seeking || video.currentTime >= src.duration) return;
    playing = audioCtx.createBufferSource();
    playing.buffer = src;
    playing.playbackRate.value = video.playbackRate;
    playing.connect(gainNode);
    relative = video.currentTime - audioCtx.currentTime * video.playbackRate;
    playing.start(0, video.currentTime);
  }
  const safeSync = safe(sync);
  function jump(sec) {
    const t = clampTime(sec);
    if (Number.isFinite(video.duration)) video.currentTime = t;
    else marked = t;
    readout(t);
  }
  function readout(t) {
    $('reelClock').textContent = fmt(t);
    $('reelTime').value = t;
    $('reelTime').style.setProperty('--pct', clamp((100 * t) / Number($('reelTime').max), 0, 100) + '%');
    $('pictureFrame').textContent = '帧 ' + Math.round(t * clip.fps);
    const focus = [];
    view.querySelectorAll('[data-hit]').forEach((b, i) => {
      const hit = video.paused
        ? Math.round(clip.events[i].time * clip.fps) === Math.round(t * clip.fps)
        : Math.abs(clip.events[i].time - t) <= 0.045;
      b.classList.toggle('active', hit);
      if (hit) focus.push(b);
    });
    if (focus.length && !$('eventScroll').matches(':hover')) {
      const pos = focus[0].offsetTop,
        box = $('eventScroll');
      if (pos < box.scrollTop || pos + focus.length * 48 > box.scrollTop + box.clientHeight)
        box.scrollTop = Math.max(0, pos - (focus[0].offsetHeight || 60));
    }
  }
  function paint(stamp) {
    if (!video || video.paused) return;
    readout(video.currentTime);
    if (playing && stamp - lastTick > 280 && video.readyState >= 3) {
      lastTick = stamp;
      if (Math.abs(relative + audioCtx.currentTime * video.playbackRate - video.currentTime) > 0.055)
        safeSync();
    }
    clockId = requestAnimationFrame(paint);
  }
  const statusCaption = () => verdict[clip.status];
  function notes() {
    $('reelStatus').textContent = statusCaption();
    $('reelStatus').className = 'pill ' + clip.status;
    $('opinions').innerHTML =
      clip.notes
        .slice()
        .reverse()
        .map(
          (
            n
          ) => `<button class="opinion" data-mark="${n.time}" data-track="${n.track}"><b>${fmt(n.time)} s · ${esc(n.track < 0 ? '视频原声' : blind ? '盲听轨道' : clip.tracks[n.track]?.label)} · ${verdict[n.status]}</b>
    <span>${esc(n.text)}</span><small>${when(n.created)}</small></button>`
        )
        .join('') || '<p class="sub">还没有复听意见</p>';
    each(view, '.opinion', (b) => {
      setTrack(+b.dataset.track);
      jump(+b.dataset.mark);
    });
  }
  async function opinion(status) {
    const t = video.readyState ? video.currentTime : marked;
    video.pause();
    const id = clip.id;
    const result = await api('reviews/note', { id, time: t, track, status, text: $('opinion').value });
    const r = reels.find((e) => e.id === id);
    r.status = result.status;
    r.note_count = result.note_count;
    if (active !== id) return;
    clip = result;
    $('opinion').value = '';
    notes();
    options();
    toast('已记录 ' + fmt(t) + ' s 的意见');
  }
  function setTrack(n) {
    if (n >= clip.tracks.length || n < -1) return;
    track = n;
    video.muted = track >= 0;
    $('channels').innerHTML = order
      .map(
        (k, i) =>
          `<button data-channel="${k}" class="${track === k ? 'on' : ''}" aria-pressed="${track === k}"><em>${String.fromCharCode(65 + i)}</em>${blind ? '盲听 ' + (i + 1) : esc(k === -1 ? '视频原声' : clip.tracks[k].label)}</button>`
      )
      .join('');
    each(view, '[data-channel]', (b) => setTrack(+b.dataset.channel));
    if (track >= 0 && Number.isFinite(video.duration))
      $('reelNotice').textContent =
        Math.abs(video.duration - clip.tracks[track].duration) > 0.06 ? '音轨与画面时长不同，按起点同步' : '';
    safeSync();
  }
  function options() {
    const rows = filtered();
    $('reelChoice').innerHTML = rows
      .map((v) => option(v.id, v.clip + ' · ' + v.title + ' · ' + verdict[v.status]))
      .join('');
    if (!rows.some((v) => v.id === active))
      $('reelChoice').innerHTML += option(active, clip.clip + ' · ' + clip.title);
    $('reelChoice').value = active;
    $('reelCount').textContent = rows.length + ' 段';
  }
  async function step(n) {
    const rows = filtered();
    if (!rows.length) {
      filter = '';
      return show(reels[0]);
    }
    const currentIndex = rows.findIndex((row) => row.id === active);
    return show(rows[(currentIndex + n + rows.length) % rows.length]);
  }
  async function startStop() {
    if (!video.paused) {
      video.pause();
      return;
    }
    if (track >= 0) {
      await context();
      await buffer(track);
    }
    await video.play();
  }
  async function show(row, at = 0) {
    if (video) {
      video.onpause = video.onseeked = video.onplaying = video.onloadedmetadata = video.onerror = null;
      video.pause();
      video.removeAttribute('src');
      video.load();
    }
    cancelAnimationFrame(clockId);
    halt();
    active = row.id;
    const next = await api('reviews/' + active);
    if (active !== next.id) return;
    clip = next;
    bank = [];
    blind = false;
    marked = at;
    order = clip.tracks.map((t, i) => i);
    if (!order.length) order = [-1];
    deskLinks(clip.project);
    history.replaceState(null, '', address('review', { clip: clip.clip, project: clip.project, at }));
    view.innerHTML =
      header() +
      `<div class="split reelGrid"><div class="vcol"><section class="card reelMain">
    <div class="hrow reelHeading"><button id="priorReel" class="icon" title="上一段">${icon('left')}</button>
    <select id="reelChoice" aria-label="视频片段"></select>
    <button id="nextReel" class="icon" title="下一段">${icon('right')}</button>
    <span class="spacer"></span><span id="reelStatus"></span></div>
    <div id="screen"><video id="film" playsinline preload="auto"></video><div id="frameTag"><span id="pictureFrame">帧 0</span> · ${clip.fps} fps</div>
    <span id="reelNotice" role="status"></span></div>
    <div class="reelControls">
     <div id="marks"></div><input id="reelTime" aria-label="复听位置" type="range" min="0" max="1" step=".0001" value="0">
     <div class="hrow"><button class="roundPlay" id="filmPlay" title="播放或暂停">${icon('play')}</button>
     <button id="prevFrame" class="icon" title="上一帧">${icon('left')}</button><button id="nextFrame" class="icon" title="下一帧">${icon('right')}</button>
     <output id="reelClock" class="timeDisplay">0.000</output><span id="reelEnd" class="sub"></span>
     <button id="reelLoop" class="icon" title="循环片段">${icon('loop')}</button>
     <div class="spacer"></div><select id="speed" aria-label="播放速度"><option value=".5">0.5×</option><option value=".75">0.75×</option><option value="1" selected>1×</option></select>
     <input aria-label="音量" id="videoVolume" type="range" min="0" max="1" step=".01" value=".8"></div>
     <div class="hrow tracksChoice"><div class="seg" id="channels"></div>
     ${order.length > 1 ? '<button id="blind" class="plain small">盲听</button>' : ''}</div>
    </div>
    </section>
    <section class="card pad"><h2>时间点意见</h2><div class="hrow noteBar">
    <input type="text" id="opinion" maxlength="1200" placeholder="写下这里需要调整的声音…">
    <button id="memoReel" class="soft">记时间点</button><button id="reviseReel" class="soft">需调整</button>
    <button id="okReel" class="primary">${icon('check')}通过</button></div><div id="opinions"></div></section>
    </div><aside class="card eventsCard">
     <div class="hrow"><h2>声音事件 <span class="badge">${clip.events.length}</span></h2><div class="spacer"></div><button class="plain small" id="cueNow">此刻反查 ${icon('right')}</button></div>
     <p class="sub">点击时间定位画面，点右侧图标编辑声音。</p>
     <div id="eventScroll">${
       clip.events
         .map(
           (
             e
           ) => `<div class="eventLine" data-hit="${e.time}"><button class="hitSeek"><time>${fmt(e.time)}</time>
     <span><b>${esc(e.title)}</b><small>${esc(e.cue)}</small></span></button>
     <a title="打开合成台" href="${esc(address('mix', { item: e.id, project: clip.project }))}">${icon('sliders')}</a></div>`
         )
         .join('') || '<p class="sub">项目内还没有该片段的声音事件。</p>'
     }</div>
     ${clip.beds.length ? `<div class="beds"><h3>持续环境声</h3>${clip.beds.map((r) => `<a href="${esc(libraryURL(r.id, clip.project))}">${icon('wave')}${esc(r.title)}</a>`).join('')}</div>` : ''}
    </aside></div>`;
    headLinks();
    options();
    notes();
    video = $('film');
    video.volume = 0.8;
    if (gainNode) gainNode.gain.value = video.volume;
    setTrack(order[Math.min(order.length - 1, 1)]);
    $('reelChoice').onchange = safe((e) => show(reels.find((r) => r.id === e.target.value)));
    click('priorReel', () => step(-1));
    click('nextReel', () => step(1));
    click('cueNow', () => {
      const t = video.readyState ? video.currentTime : marked;
      const match = clip.events.find((e) => Math.round(e.time * clip.fps) === Math.round(t * clip.fps));
      location.href = address('', {
        project: clip.project,
        clip: clip.clip,
        at: match?.time ?? fmt(t),
        exact: match ? 1 : 0,
      });
    });
    click('filmPlay', startStop);
    click('film', startStop);
    click('prevFrame', () => {
      video.pause();
      jump(video.currentTime - 1 / clip.fps);
    });
    click('nextFrame', () => {
      video.pause();
      jump(video.currentTime + 1 / clip.fps);
    });
    click('reelLoop', () => {
      $('reelLoop').classList.toggle('on', (video.loop = !video.loop));
    });
    if ($('blind'))
      click('blind', () => {
        blind = !blind;
        if (blind) {
          for (let i = order.length - 1; i > 0; i--) {
            const j = Math.floor(Math.random() * (i + 1));
            [order[i], order[j]] = [order[j], order[i]];
          }
        }
        $('blind').textContent = blind ? '揭晓' : '盲听';
        setTrack(blind ? order[0] : track);
        notes();
      });
    $('videoVolume').oninput = (e) => {
      video.volume = Number(e.target.value);
      e.target.style.setProperty('--pct', video.volume * 100 + '%');
      if (gainNode) gainNode.gain.value = video.volume;
    };
    $('speed').onchange = (e) => {
      video.playbackRate = Number(e.target.value);
      safeSync();
    };
    each(view, '.hitSeek', (b, i) => {
      video.pause();
      jump(clip.events[i].time);
    });
    click('memoReel', () => working('memoReel', () => opinion('note')));
    click('okReel', () => working('okReel', () => opinion('approved')));
    click('reviseReel', () => working('reviseReel', () => opinion('revise')));
    $('reelTime').oninput = (e) => jump(+e.target.value);
    $('opinion').onfocus = () => video.pause();
    video.onloadedmetadata = () => {
      if (video.id !== 'film' || active !== row.id) return;
      $('reelEnd').textContent = '/ ' + fmt(video.duration) + ' s';
      $('reelTime').max = video.duration;
      $('marks').innerHTML = clip.events
        .map((e) => `<i style="left:${clamp((e.time / video.duration) * 100, 0, 100)}%"></i>`)
        .join('');
      jump(marked);
      setTrack(track);
    };
    video.onplaying = () => {
      cancelAnimationFrame(clockId);
      $('filmPlay').innerHTML = icon('pause');
      safeSync();
      clockId = requestAnimationFrame(paint);
    };
    video.onpause = video.onended = () => {
      halt();
      $('filmPlay').innerHTML = icon('play');
      readout(video.currentTime);
    };
    video.onwaiting = video.onseeking = halt;
    video.onseeked = () => {
      readout(video.currentTime);
      safeSync();
    };
    video.onerror = () => {
      $('reelNotice').textContent = '无法解码视频，请确认浏览器支持该格式';
    };
    video.src = '/api/reviews/' + row.id + '/video';
  }
  if (!reels.length) {
    view.innerHTML =
      header() +
      `<div class="card deskEmpty">${icon('video')}<h2>添加第一段复听视频</h2><p>导入一段实录和多个版本的 WAV，同一时刻切换试听。</p></div>`;
    headLinks();
    return;
  }
  document.addEventListener(
    'keydown',
    safe(async (e) => {
      if (!keyReady(e)) return;
      if (e.code === 'Space') {
        e.preventDefault();
        await startStop();
      }
      if (/^[1-6]$/.test(e.key) && order[+e.key - 1] != null) setTrack(order[+e.key - 1]);
      if (['ArrowLeft', 'ArrowRight'].includes(e.key)) {
        e.preventDefault();
        video.pause();
        jump(video.currentTime + (e.key === 'ArrowLeft' ? -1 : 1) / clip.fps);
      }
    })
  );
  document.addEventListener('visibilitychange', () => {
    if (document.hidden) video?.pause();
  });
  await show(
    reels.find((r) => r.clip === qp.get('clip')) || reels[0],
    Math.max(0, Number(qp.get('at')) || 0)
  );
}
