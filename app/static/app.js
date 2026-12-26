'use strict';

click('agentAccess', () => location.assign('/agents'));
const params = new URLSearchParams(location.search);
const scenes = ['library', 'cue', 'create'];
let debounce,
  initial = true;
const matches = (it, project) =>
  it && (project === all || it.project === project || it.projects.includes(project));
const line = (id, i, s) =>
  `<button id="${id}" class="modalLine">${icon(i)}<span class="itemTitle">${esc(s)}</span></button>`;

function filterOptions() {
  const values = state.facets.collections;
  const selectedModel = $('modelFilter').value;
  const names = state.facets.models || [];
  $('modelFilter').innerHTML =
    option('', '全部模型') +
    names
      .map((n) =>
        option(
          n,
          n
            .split('/')
            .at(-1)
            .replace('stable-audio-3-', '')
            .replace('Qwen3-TTS-12Hz-1.7B-CustomVoice-8bit', 'Qwen3-TTS')
            .replace('small-music', 'Small Music')
            .replace('small-sfx', 'Small SFX')
            .replace(/^medium$/, 'Medium')
        )
      )
      .join('');
  if (names.includes(selectedModel)) $('modelFilter').value = selectedModel;
  const groups = [...new Set(values.filter((r) => scope === all || scope === r.project).map((r) => r.name))];
  const prev = $('collection').value;
  $('collection').innerHTML = option('', '全部分组') + groups.map((g) => option(g, g)).join('');
  if (groups.includes(prev)) $('collection').value = prev;
  $('groupNames').innerHTML = groups.map((g) => option(g, g)).join('');
  const clip = $('clipId').value;
  $('clipId').innerHTML =
    option('', '选择片段') +
    state.facets.clips.map((id) => option(id, [id, state.clips[id]].filter(Boolean).join(' · '))).join('');
  if (state.facets.clips.includes(clip)) $('clipId').value = clip;
}

function setMode(next) {
  mode = next;
  $('browser').hidden = mode === 'create';
  $('composer').hidden = mode !== 'create';
  $('cueForm').hidden = mode !== 'cue';
  $('listTitle').textContent = mode === 'cue' ? '事件反查' : '声音素材';
  for (const key of scenes) {
    const button = $(key + 'Mode');
    button.classList.toggle('active', key === next);
    button.setAttribute('aria-pressed', String(key === next));
  }
  if (mode === 'create') $('generateCollection').value = $('collection').value;
}

function goDesk(page) {
  const query = new URLSearchParams();
  if (current && page !== 'review') {
    query.set('item', current.id);
    query.set('project', current.view_project);
  } else if (scope !== all) query.set('project', scope);
  if (page === 'review' && mode === 'cue' && $('clipId').value) {
    query.set('clip', $('clipId').value);
    query.set('at', $('at').value || 0);
  }
  location.href = '/' + page + '?' + query;
}
function voiceStudio(item) {
  const project = item?.project ?? (mode === 'create' ? $('dest').value : scope === all ? '' : scope);
  const query = new URLSearchParams({ project });
  if (item?.speech) query.set('item', item.id);
  location.href = '/voice?' + query;
}
click('voiceMode', () => voiceStudio());
click('taskVoice', () => voiceStudio());
click('openMusic', () => goDesk('music'));
click('openMix', () => goDesk('mix'));
click('openPack', () => goDesk('delivery'));
click('reviewMode', () => goDesk('review'));
function clearFilters() {
  clearTimeout(debounce);
  for (const k of ['search', 'collection', 'usage', 'modelFilter', 'clipId', 'at']) $(k).value = '';
  $('window').value = '0.1';
  $('field').value = 'all';
  favorites = false;
  offset = 0;
}
function clearPage() {
  clearFilters();
  return loadPage({ reset: true });
}

async function setScope(project) {
  ++searching;
  choose(null);
  $('rows').replaceChildren();
  scope = project;
  localStorage.setItem(storageKey('scope'), scope);
  $('scope').textContent = scope === all ? '全部项目' : proj(scope);
  $('dest').value = scope === all ? '' : scope;
  const modelsReady = loadModels();
  ab = null;
  follows = false;
  filterOptions();
  $('generateCollection').value = '';
  return Promise.all([clearPage(), modelsReady]);
}

function addProject() {
  modal(
    '新建项目',
    '<label>项目名称<input id="projectName" type="text" placeholder="输入游戏或项目名称" maxlength="64"></label><p>多个项目可以共用原声，分开保存标注和剪辑。</p><button id="saveProject" class="primary">创建项目</button>'
  );
  click('saveProject', async () => {
    const result = await api('project', { name: $('projectName').value });
    await refresh(true);
    panel.close();
    await setScope(result.project);
  });
  $('projectName').onkeydown = (e) => {
    if (e.key === 'Enter') $('saveProject').click();
  };
  $('projectName').focus();
}
click('newProject', addProject);
click('projects', () => {
  const ps = [all, '', ...state.projects];
  modal(
    '项目空间',
    ps
      .map(
        (p, i) => `<button class="modalLine ${scope === p ? 'active' : ''}" data-proj="${i}">
  ${icon(i === 0 ? 'layers' : 'folder')}<span class="itemTitle">${esc(p === all ? '全部项目' : proj(p))}</span>
  <span class="spacer"></span>${p === all ? state.facets.total : state.facets.counts[p] || 0}</button>`
      )
      .join('') +
      '<button class="primary" id="addProject">' +
      icon('plus') +
      '新建项目</button>'
  );
  body.querySelectorAll('[data-proj]').forEach(
    (b) =>
      (b.onclick = safe(async () => {
        panel.close();
        await setScope(ps[b.dataset.proj]);
      }))
  );
  click('addProject', addProject);
});

function edit(item) {
  modal(
    '编辑素材',
    `<label>素材名称<input id="name" type="text" maxlength="80" value="${esc(item.title)}"></label>
  <label>主项目<select id="home">${selectOptions(item.project)}</select></label><div id="extra"></div>
  <p>名称和收藏属于共享原声。关联项目可以各自保存分组、剪辑和用途，解除关联会保留原标注。</p>
  <button id="save" class="primary">保存更改</button>`
  );
  $('extra').innerHTML = state.projects.length
    ? '<label>同时关联</label>' +
      state.projects
        .map(
          (p) =>
            `<label><input type="checkbox" value="${esc(p)}" ${item.projects.includes(p) ? 'checked' : ''}> ${esc(p)}</label>`
        )
        .join('')
    : '';
  if (item.speech) {
    $('home').disabled = true;
    $('home').after('配音保留原音色所属项目，可关联到其他项目。');
  }
  $('home').onchange = () =>
    body
      .querySelectorAll('#extra input')
      .forEach((c) => (c.parentElement.hidden = c.value === $('home').value));
  $('home').onchange();
  click('save', async () => {
    const project = $('home').value;
    const projects = [...body.querySelectorAll('#extra input:checked')]
      .map((i) => i.value)
      .filter((v) => v !== project);
    const updated = await api('update', { id: item.id, title: $('name').value, project, projects });
    panel.close();
    await refresh(true);
    if (!matches(updated, scope)) await setScope(project);
    await choose(item.id, matches(updated, scope) && scope !== all ? scope : project);
    toast('项目与名称已保存');
  });
}
click('editTitle', () => edit(current));
click('more', () => {
  const it = current;
  modal(
    it.title,
    line('rename', 'edit', '编辑名称与归属项目') +
      line('asMusic', 'music', '在配乐台调整循环') +
      (it.type === 'music' ? line('asMix', 'sliders', '在合成台使用片段') : '') +
      line('copyId', 'copy', '复制素材 ID') +
      line('copyUrl', 'copy', '复制本机详情链接') +
      line('finder', 'folder', '在访达中显示原声') +
      line('saveCopy', 'export', '导出到其他项目')
  );
  click('asMusic', () => goDesk('music'));
  if ($('asMix')) click('asMix', () => goDesk('mix'));
  click('rename', () => edit(it));
  click('finder', () => api('reveal', { item: it.id }));
  click('saveCopy', exportModal);
  click('copyId', async () => {
    await navigator.clipboard.writeText(it.id);
    panel.close();
    toast('素材 ID 已复制');
  });
  click('copyUrl', async () => {
    const target = new URL(location.origin);
    target.search = new URLSearchParams({ item: it.id, project: it.view_project }).toString();
    await navigator.clipboard.writeText(target.href);
    panel.close();
    toast('链接已复制，仅本机工作区可用');
  });
});

async function toggleFavorite(it) {
  const updated = await api('update', { id: it.id, favorite: !it.favorite });
  if (current?.id === it.id) {
    current.favorite = updated.favorite;
    drawDetails();
  }
  await refresh(true);
}
click('fav', () => toggleFavorite(current));

async function filterBy(field, q) {
  setMode('library');
  scope = all;
  localStorage.setItem(storageKey('scope'), all);
  $('scope').textContent = '全部项目';
  clearFilters();
  filterOptions();
  $('field').value = field;
  $('search').value = q;
  await loadPage({ reset: true });
}
async function goToCue(clip, time, it) {
  setMode('cue');
  clearFilters();
  $('clipId').value = clip;
  $('at').value = time;
  $('window').value = '0';
  if (scope !== all && !matches(it, scope)) {
    scope = all;
    $('scope').textContent = '全部项目';
    filterOptions();
  }
  await loadPage({ reset: true, prefer: it.id, keep: true });
  if (matchMedia('(max-width:850px)').matches) $('browser').scrollIntoView();
}

function query() {
  const values = {
    limit: pageSize,
    offset,
    order: reverse ? 'old' : 'new',
    field: $('field').value,
    q: $('search').value.trim(),
    collection: $('collection').value,
    usage: $('usage').value,
    model: $('modelFilter').value,
  };
  if (scope !== all) values.project = scope;
  if (favorites) values.favorite = 1;
  if (mode === 'cue' && $('clipId').value) {
    values.clip = $('clipId').value;
    if ($('at').value !== '') {
      values.at = $('at').value;
      values.tolerance = $('window').value;
    }
  }
  return new URLSearchParams(values);
}

function highlight() {
  $('rows')
    .querySelectorAll('.row')
    .forEach((row) => {
      row.classList.toggle('selected', row.dataset.id === selected);
      row.setAttribute('aria-current', String(row.dataset.id === selected));
    });
  updateIcons();
  renderCompare();
}
function renderCompare() {
  const bar = $('compareBar');
  bar.hidden = !ab;
  $('compare').classList.toggle('on', !!ab);
  if (!ab) return;
  bar.innerHTML =
    [0, 1]
      .map(
        (
          k
        ) => `<button class="soft ${selected === ab[k]?.id ? 'selected' : ''}" data-ab="${k}" ${ab[k] ? '' : 'disabled'}>
  <span class="itemTitle">${'AB'[k]} · ${esc(ab[k]?.title || '点选另一条')}</span></button>`
      )
      .join('') + `<button title="退出对比" class="icon" id="quitAB">${icon('close')}</button>`;
  bar.querySelectorAll('[data-ab]').forEach((b) => (b.onclick = safe(() => switchAB(+b.dataset.ab))));
  click('quitAB', () => {
    ab = null;
    renderCompare();
  });
}
async function switchAB(k) {
  if (!ab?.[k]) return;
  follows = false;
  if (await choose(ab[k].id, ab[k].view_project)) await play(true);
}
click('compare', () => {
  if (!current) return toast('请先选择一条素材');
  ab = ab ? null : [currentRef(current)];
  renderCompare();
  if (ab) toast('选择另一条声音，按 A 或 B 切换试听');
});

function renderRows() {
  $('all').classList.toggle('active', !favorites);
  $('favorites').classList.toggle('active', favorites);
  $('sorting').textContent = reverse ? '最早加入' : '最新加入';
  $('nItems').textContent = total.toLocaleString('zh-CN');
  $('clear').hidden = !(
    $('search').value ||
    $('collection').value ||
    $('usage').value ||
    $('modelFilter').value ||
    favorites ||
    $('clipId').value
  );
  $('prev').disabled = offset <= 0;
  $('next').disabled = offset + pageSize >= total;
  $('pageLabel').textContent = (total ? 1 + offset / pageSize : 0) + ' / ' + Math.ceil(total / pageSize);
  $('result').textContent = total
    ? `${offset + 1}–${offset + state.items.length} 条，共 ${total.toLocaleString('zh-CN')} 条`
    : '暂无结果';
  const rows = $('rows');
  rows.innerHTML =
    state.items
      .map((it) => {
        const count = it.source_count ? it.source_count + ' 条原料' : it.seed != null ? '#' + it.seed : '';
        const time =
          mode === 'cue' && it.event_hit ? (it.event_hit === 'bed' ? '环境声' : it.event_hit) : null;
        const info = [
          time ||
            (it.speech ? `${it.speech.profile.name} · ${it.speech.scene}` : it.collection) ||
            proj(it.view_project),
          it.duration.toFixed(2) + ' s',
          count,
        ].filter(Boolean);
        return `<div class="row" data-id="${it.id}" tabindex="0" role="group">
   <button class="listen" data-id="${it.id}" title="试听 ${esc(it.title)}">${icon('play')}</button>
   <div class="rowInfo"><div class="rowTitle"><span title="${esc(it.title)}">${esc(it.title)}</span></div>
   <div class="rowMeta">${esc(info.join('  ·  '))}</div></div>
   ${mark(it.type)}
   <button class="icon fav ${it.favorite ? 'on' : ''}" title="收藏或取消收藏">${icon('heart')}</button>
  </div>`;
      })
      .join('') ||
    `<div class="empty">${icon('library')}<p>${state.facets.total ? '没有匹配的素材' : '素材库还是空的'}</p>
  <small>${state.facets.total ? '试试其他关键词，或清空筛选。' : '拖入 WAV 文件，或点击上方的导入按钮。'}</small></div>`;
  rows.querySelectorAll('.row').forEach((row, n) => {
    const it = state.items[n];
    row.onclick = safe(async (e) => {
      if (e.target.closest('.fav')) return toggleFavorite(it);
      follows = false;
      const listen = e.target.closest('.listen');
      if (ab && ab[0].id !== it.id) ab[1] = currentRef(it);
      if (it.id !== selected || it.view_project !== current?.view_project) {
        const ready = await choose(it.id, it.view_project, { mobile: !listen });
        if (ready && (listen || ab)) await play(true);
      } else {
        if (listen) toggle();
        else if (ab) {
          renderCompare();
          await play(true);
        } else if (matchMedia('(max-width:850px)').matches)
          document.querySelector('.workspace').scrollIntoView();
      }
    });
    row.onkeydown = (e) => {
      if (e.key === 'Enter' && e.target === row) row.click();
    };
  });
  highlight();
}

async function loadPage({ reset = false, prefer, keep = false, passive = false } = {}) {
  const token = ++searching;
  if (reset) offset = 0;
  const filters = query().toString();
  const page = await api('items?' + filters);
  if (token !== searching || filters !== query().toString()) return;
  total = page.total;
  if (offset && offset >= total) {
    offset = Math.floor(Math.max(0, total - 1) / pageSize) * pageSize;
    return loadPage({ keep, passive });
  }
  state.items = page.items;
  renderRows();
  if (!passive) $('rows').scrollTop = 0;
  if (keep) return;
  if (mode === 'create' && passive) return;
  const chosen = state.items.find((it) => it.id === (prefer || selected)) || state.items[0];
  if (passive && current && !favorites) return;
  if (chosen?.id !== selected || chosen?.view_project !== current?.view_project || !current) {
    await choose(chosen?.id, chosen?.view_project);
  }
}

function filterChanged() {
  clearTimeout(debounce);
  follows = false;
  ++searching;
  debounce = setTimeout(() => loadPage({ reset: true }).catch(report), 120);
}
$('search').oninput = filterChanged;
$('at').oninput = filterChanged;
for (const id of ['collection', 'usage', 'modelFilter', 'field', 'clipId', 'window']) {
  $(id).onchange = () => {
    if (id === 'clipId') $('at').value = '';
    filterChanged();
  };
}
click('clear', clearPage);
click('prev', () => {
  offset = Math.max(0, offset - pageSize);
  return loadPage();
});
click('next', () => {
  if (offset + pageSize < total) offset += pageSize;
  return loadPage();
});
click('favorites', () => {
  favorites = true;
  return loadPage({ reset: true });
});
click('all', () => {
  favorites = false;
  return loadPage({ reset: true });
});
click('sort', () => {
  reverse = !reverse;
  return loadPage({ reset: true });
});
click('libraryMode', () => {
  if (mode === 'library') return;
  setMode('library');
  return clearPage();
});
click('cueMode', () => {
  if (mode === 'cue') return;
  setMode('cue');
  clearFilters();
  $('clipId').value = state.facets.clips[0] || '';
  if (!$('clipId').value) toast('还没有登记实录片段，可通过项目清单或本地 API 登记事件');
  return loadPage({ reset: true });
});
click('createMode', () => setMode('create'));

click('import', () => $('files').click());
async function importFiles(files) {
  const project = mode === 'create' ? $('dest').value : scope === all ? '' : scope;
  const collection = mode === 'create' ? $('generateCollection').value : $('collection').value;
  const usage =
    mode === 'create' ? (isMusic() ? 'music' : 'import') : $('usage').value === 'music' ? 'music' : 'import';
  const errors = [];
  let count = 0,
    last;
  for (const f of files) {
    try {
      if (!/\.wav$/i.test(f.name)) throw Error('只支持 WAV 文件');
      if (f.size > 128 * 1024 * 1024) throw Error('单个 WAV 不能超过 128 MiB');
      const title = f.name.slice(0, -4).slice(0, 80) || '本地音效';
      last = await api('import?' + new URLSearchParams({ title, project, collection, usage }), f);
      count++;
    } catch (e) {
      errors.push(f.name + ' · ' + e.message);
    }
  }
  if (last) {
    setMode('library');
    clearFilters();
    await refresh(true);
    await choose(last.id);
    $('rows').scrollTop = 0;
  }
  if (errors.length)
    modal(
      '已导入 ' + count + ' 条，失败 ' + errors.length + ' 条',
      '<div class="text">' + esc(errors.join('\n')) + '</div>'
    );
  else if (last) toast('已导入 ' + count + ' 条到 ' + proj(project));
}
$('files').onchange = async (e) => {
  try {
    await importFiles([...e.target.files]);
  } catch (e) {
    report(e);
  } finally {
    $('files').value = '';
  }
};
window.ondragover = (e) => e.preventDefault();
window.ondrop = (e) => {
  e.preventDefault();
  if (!panel.open) importFiles([...e.dataTransfer.files]).catch(report);
};
click('help', () => {
  const tips = state.warnings?.length ? `<p class="error">${esc(state.warnings.join('\n'))}</p>` : '';
  modal(
    'SoundBench · ' + esc(state.release),
    tips +
      '<p>素材库可以按项目、分组、种子和原始提示词查找声音。打开制作记录，点播放试听单层，点名称查看来源或引用。</p>' +
      '<div class="text">/　搜索素材\n空格　播放或暂停\nA / B　切换对比声音\n⌘ / Ctrl + 回车　提交当前生成任务</div>' +
      '<p>拖动波形两端裁剪，点波形定位。橙色的保存按钮表示本浏览器有草稿。保存剪辑后，当前项目会记住参数，其他项目保留自己的选区。</p>' +
      '<p>事件反查按片段编号和秒数定位触发项。环境声会贯穿整段。记录里出现某文件不代表已经验收或获得使用授权。</p>' +
      '<p>导入支持 380 秒内的 WAV。关闭网页后本地服务继续运行，卸载磁盘前请停止服务。</p>' +
      '<div class="text mono">./soundbench search "金属" --field prompt\n./soundbench status</div>' +
      (state.model.available ? '<p>Powered by Stability AI · 请单独核对模型和输出授权。</p>' : '')
  );
});
document.addEventListener('keydown', (e) => {
  if (panel.open || e.isComposing) return;
  if ((e.metaKey || e.ctrlKey) && e.key === 'Enter' && mode === 'create') {
    e.preventDefault();
    $('create').click();
    return;
  }
  if (e.target.matches('input,textarea,select,[contenteditable]') || e.metaKey || e.ctrlKey || e.altKey)
    return;
  if (e.key === '/' && mode !== 'create') {
    e.preventDefault();
    $('search').focus();
    $('search').select();
    return;
  }
  if (e.code === 'Space') {
    e.preventDefault();
    if (!e.repeat) toggle();
  }
  if (ab && ['a', 'b'].includes(e.key.toLowerCase()))
    switchAB(e.key.toLowerCase() === 'a' ? 0 : 1).catch(report);
});

// Focus and timer polls must not supersede the first page load or a user action.
let pendingRefresh = 0;
async function refresh(force = false) {
  if (!force && pendingRefresh) return;
  pendingRefresh++;
  try {
    await refreshView(force);
  } finally {
    pendingRefresh--;
  }
}
async function refreshView(force) {
  const token = ++refreshing;
  const next = await api('summary' + (force || initial || !state.version ? '' : '?since=' + state.version));
  if (token !== refreshing) return;
  document.body.classList.remove('offline');
  if (!next.app) {
    if (retryInventory) await loadModels();
    else if (inventory && $('model').textContent === '连接中断') drawModel();
    return;
  }
  const first = initial;
  const dest = $('dest').value;
  state = { ...next, items: state.items };
  if (first) {
    const remembered = localStorage.getItem(storageKey('scope'));
    scope = params.get('project') ?? (params.has('item') || params.has('q') ? all : (remembered ?? all));
  }
  if (scope !== all && scope && !state.projects.includes(scope)) scope = all;
  $('scope').textContent = scope === all ? '全部项目' : proj(scope);
  $('dest').innerHTML = selectOptions(first ? (scope === all ? '' : scope) : dest);
  filterOptions();
  await loadModels();
  if (token !== refreshing) return;
  if (first) {
    initial = false;
    if (['sfx', 'music'].includes(params.get('create'))) {
      setMode('create');
      changeTask(params.get('create'));
    }
    if (Object.hasOwn(kinds, params.get('usage'))) $('usage').value = params.get('usage');
    const deep = params.get('item');
    $('search').value = params.get('q') || '';
    if (deep && !$('search').value) {
      $('field').value = 'id';
      $('search').value = deep;
    }
    if (params.has('clip')) {
      setMode('cue');
      $('clipId').value = params.get('clip');
      $('at').value = params.get('at') || '';
      if (params.get('exact') === '1') $('window').value = '0';
    }
    await loadPage({ prefer: deep || localStorage.getItem(storageKey('selected')) });
    if (next.warnings?.length) toast(next.warnings[0], true);
  } else {
    await loadPage({ passive: true });
  }
  if (token === refreshing) jobUI();
}

async function heartbeat(force = false) {
  try {
    await refresh(force);
  } catch (e) {
    $('model').textContent = '连接中断';
    document.body.classList.add('offline');
    if (force) report(e);
  }
}
heartbeat(true);
setInterval(() => {
  if (!document.hidden) heartbeat();
}, 1800);
window.onfocus = () => heartbeat();
