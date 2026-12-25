'use strict';
async function deliveryDesk(project, id) {
  if (project == null) project = id ? (await api(itemURL(id))).project : state.projects[0] || '';
  deskLinks(project, id);
  let plan,
    selection = new Map(),
    records = await api('deliveries?' + new URLSearchParams({ project })),
    queryEpoch = 0,
    page = 0,
    debounce,
    version = 0;
  const available = state.facets.collections.filter((r) => r.project === project);
  view.innerHTML = `<div class="deskTitle"><h1>批量交付</h1>
 <select id="packProject" aria-label="交付项目">${selectOptions(project)}</select><span class="spacer"></span>
 <button id="recentPacks" class="soft">${icon('history')}交付记录 · ${records.length}</button></div>
 <div class="split packGrid">
 <section class="card pad pickPack"><div class="hrow"><h2>项目素材</h2><span id="found" class="badge"></span><span class="spacer"></span>
 <button id="selectAll" class="plain small">加入全部结果</button></div>
 <input id="findSound" type="search" placeholder="搜索名称、提示词或文件路径">
 <div class="hrow"><select id="packGroup" aria-label="分组">${option('', '全部分组') + available.map((x) => option(x.name, x.name)).join('')}</select>
 <select id="packType" aria-label="用途">${
   option('', '全部用途') +
   Object.keys(kinds)
     .map((k) => option(k, kinds[k]))
     .join('')
 }</select></div>
 <div id="packResults"></div>
 <div class="hrow"><button id="packPrev" class="icon">${icon('left')}</button><span id="pageNumber" class="sub"></span><button id="packNext" class="icon">${icon('right')}</button></div>
 </section>
 <section class="card pad vcol packPanel">
 <div class="hrow"><h2>交付清单 <span id="included" class="badge"></span></h2><span class="spacer"></span>
 <button id="emptyPack" class="plain small">清空</button></div>
 <p class="sub">自动选择已批准的版本，未选版时使用原件。每次写入独立目录，不修改游戏文件。</p>
 <div class="hrow packOptions"><label class="checkrow"><input type="checkbox" id="delta">仅导出新增和变化</label><span class="spacer"></span><span class="sub" id="basePack"></span></div>
 <div id="picked"></div>
 <div id="planResult"></div>
 <div class="hrow foot"><span id="amount" class="sub"></span><span class="spacer"></span>
 <button id="checkPack" class="soft">${icon('check')}预检</button>
 <button id="commitPack" class="primary" disabled>${icon('pack')}生成交付目录</button></div></section></div>`;
  $('packProject').onchange = (e) => (location.href = address('delivery', { project: e.target.value }));
  function reset() {
    version++;
    plan = null;
    $('commitPack').disabled = true;
    $('planResult').textContent = '';
    $('included').textContent = selection.size;
    $('checkPack').disabled = !selection.size;
    $('amount').textContent = selection.size ? '等待预检' : '请先选择素材';
    $('basePack').textContent = records.length ? '对比第 ' + records[0].number + ' 次清单' : '第一次交付';
  }
  function add(r) {
    if (!selection.has(r.id)) {
      if (selection.size >= 500) throw Error('一次最多 500 条，请按分组交付');
      const fallback = (r.title || '').replace(/[\\/:<>|?*"']/g, '_').replace(/^[. ]+|[. ]+$/g, '') || r.id;
      selection.set(r.id, {
        id: r.id,
        title: r.title,
        target: r.target || fallback + '.wav',
        mode: 'auto',
        selected: r.selected,
      });
    }
  }
  function list() {
    reset();
    $('picked').innerHTML =
      Array.from(selection.values())
        .map(
          (r) => `<div class="packRow" data-item="${r.id}">
     <label><span>${esc(r.title)}</span><input type="text" value="${esc(r.target)}" maxlength="480" aria-label="目标相对路径"></label>
     <select aria-label="交付方式">${option('auto', r.selected ? '已选版本' : '自动 · 原件') + option('original', '原件') + option('edit', '已存剪辑')}</select>
     <small class="pill" hidden></small>
     <button title="移除" class="icon">${icon('close')}</button></div>`
        )
        .join('') || '<div class="deskEmpty"><p>从项目素材中添加声音，或按分组整批加入。</p></div>';
    view.querySelectorAll('.packRow').forEach((row) => {
      const r = selection.get(row.dataset.item);
      const input = row.querySelector('input'),
        select = row.querySelector('select');
      select.value = r.mode;
      input.oninput = () => {
        r.target = input.value;
        invalidate();
      };
      select.onchange = () => {
        r.mode = select.value;
        invalidate();
      };
      row.querySelector('button').onclick = () => {
        selection.delete(r.id);
        list();
      };
    });
    view
      .querySelectorAll('[data-pick]')
      .forEach((b) => b.classList.toggle('selected', selection.has(b.dataset.pick)));
  }
  function invalidate() {
    reset();
    view.querySelectorAll('.packRow small').forEach((e) => (e.hidden = true));
  }
  function params(offset, limit = 35) {
    return (
      'items?' +
      new URLSearchParams({
        project,
        limit,
        offset,
        q: $('findSound').value,
        collection: $('packGroup').value,
        usage: $('packType').value,
      })
    );
  }
  async function search() {
    const token = ++queryEpoch;
    const data = await api(params(page * 35));
    if (token !== queryEpoch) return;
    $('found').textContent = data.total;
    $('packPrev').disabled = !page;
    $('packNext').disabled = (page + 1) * 35 >= data.total;
    $('pageNumber').textContent = page + 1 + ' / ' + Math.max(1, Math.ceil(data.total / 35));
    $('packResults').innerHTML =
      data.items
        .map(
          (r) => `<button class="pickLine ${selection.has(r.id) ? 'selected' : ''}" data-pick="${r.id}">
    <span><b>${esc(r.title)}</b><small>${esc(r.collection || kinds[r.type])} · ${fmt(r.duration)} s ${r.selected ? '· 已选版' : ''}</small></span>${icon('plus')}${icon('check')}</button>`
        )
        .join('') || '<p class="sub">没有符合条件的文件</p>';
    $('packResults').scrollTop = 0;
    each(view, '[data-pick]', (b, i) => {
      const r = data.items[i];
      if (selection.has(r.id)) selection.delete(r.id);
      else add(r);
      list();
    });
  }
  function payload() {
    return {
      project,
      items: Array.from(selection.values(), (r) => ({ id: r.id, target: r.target, mode: r.mode })),
      changed_only: $('delta').checked,
    };
  }
  async function preview() {
    const start = version;
    const data = await api('deliver', payload());
    if (start !== version) return;
    plan = data;
    const missing = data.items.filter(
      (r) => !r.rights || Object.values(r.input_rights).some((v) => !v)
    ).length;
    const changes = { same: '相同', changed: '变化', added: '新增' };
    view.querySelectorAll('.packRow').forEach((row, i) => {
      const badge = row.querySelector('small'),
        it = data.items[i];
      badge.textContent = changes[it.change];
      badge.className = 'pill ' + it.change;
      badge.hidden = false;
    });
    $('commitPack').disabled = !data.files;
    $('amount').textContent = data.files + ' 个文件 · ' + bytesLabel(data.bytes);
    $('planResult').innerHTML = `<div class="notice"><b>${data.files ? '预检通过' : '没有需要导出的变化'}</b>
    <span>${Object.entries(changes)
      .map(([k, v]) => v + ' ' + data.items.filter((r) => r.change === k).length)
      .join('   /   ')}</span>
    ${missing ? `<p>${missing} 条素材或原料未填写授权说明，请在使用前核实。</p>` : ''}
    ${data.removed.length ? `<details><summary>上一批有 ${data.removed.length} 条未列入本次，旧文件会保留</summary>${data.removed.map((s) => '<div>' + esc(s) + '</div>').join('')}</details>` : ''}
    </div>`;
  }
  function reveal(id) {
    return api('reveal', { project, delivery: id });
  }
  async function commit() {
    if (!plan) return;
    const start = version;
    try {
      const r = await api('deliver', { ...payload(), apply: true, token: plan.token });
      records = await api('deliveries?' + new URLSearchParams({ project }));
      $('recentPacks').innerHTML = icon('history') + '交付记录 · ' + records.length;
      reset();
      $('planResult').innerHTML =
        `<div class="notice" id="packDone"><b>已交付 ${r.files} 个文件 · 第 ${r.number} 批</b>
     <code>${esc(r.path)}</code><button class="plain" id="locatePack">${icon('folder')}在访达显示</button></div>`;
      click('locatePack', () => reveal(r.id));
      $('amount').textContent = '已保存清单与文件摘要';
    } catch (e) {
      if (start === version) invalidate();
      throw e;
    }
  }
  click('recentPacks', () => {
    modal(
      '交付记录',
      records
        .map(
          (
            r
          ) => `<div class="notice"><b>第 ${r.number} 批 · ${when(r.created)}</b><span>${r.changed_only ? '差量' : '完整'} · ${r.files} 个文件 · ${bytesLabel(r.bytes)}</span>
   <code>${esc(r.path)}</code><button class="plain" data-delivery="${r.id}">${icon('folder')}在访达显示</button></div>`
        )
        .join('') || '<p class="sub">此项目还没有交付记录</p>'
    );
    each(body, '[data-delivery]', (b) => reveal(b.dataset.delivery));
  });
  click('selectAll', () =>
    working('selectAll', async () => {
      const token = ++queryEpoch,
        rows = [];
      let next;
      do {
        next = await api(params(rows.length, 100));
        if (token !== queryEpoch) return;
        if (next.total > 500) throw Error('结果超过 500 条，请使用分组或类型筛选');
        rows.push(...next.items);
      } while (rows.length < next.total && next.items.length);
      if (new Set([...selection.keys(), ...rows.map((r) => r.id)]).size > 500) throw Error('一次最多 500 条');
      rows.forEach(add);
      list();
    })
  );
  click('packNext', () => {
    page++;
    return search();
  });
  click('packPrev', () => {
    page--;
    return search();
  });
  click('emptyPack', () => {
    selection.clear();
    list();
  });
  $('delta').onchange = invalidate;
  click('checkPack', () => working('checkPack', preview));
  click('commitPack', async () => {
    const b = $('commitPack');
    b.disabled = true;
    await commit();
  });
  $('findSound').oninput = () => {
    queryEpoch++;
    page = 0;
    clearTimeout(debounce);
    debounce = setTimeout(safe(search), 160);
  };
  $('packGroup').onchange = $('packType').onchange = safe(() => {
    page = 0;
    return search();
  });
  if (id) add(await api(itemURL(id, project)));
  list();
  await search();
}
