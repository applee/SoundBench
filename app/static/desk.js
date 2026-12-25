'use strict';
const qp = new URLSearchParams(location.search);
const deskPage = location.pathname.slice(1);
const view = $('work');
const fmt = (x, n = 3) => Number(x || 0).toFixed(n);
const bytesLabel = (n) => (n >= 1048576 ? fmt(n / 1048576, 1) + ' MiB' : Math.ceil(n / 1024) + ' KiB');
const shortTime = (n) => Math.floor(n / 60) + ':' + fmt(n % 60, 2).padStart(5, '0');
const address = (page, params = {}) =>
  '/' +
  page +
  '?' +
  new URLSearchParams(Object.fromEntries(Object.entries(params).filter(([, v]) => v != null)));
const libraryURL = (id, project) => address('', { item: id, project });
const itemURL = (id, project) => address('api/items/' + id, { project }).slice(5);
const each = (root, sel, fn) =>
  root.querySelectorAll(sel).forEach((b, i) => (b.onclick = safe((e) => fn(b, i, e))));
const numberField = (id, label, value, min, max, step = 0.001, extra = '') =>
  `<label>${esc(label)}<input type="number" id="${id}" step="${step}" min="${min}" max="${max}" value="${esc(value)}" ${extra}></label>`;
const val = (id) => {
  const el = $(id),
    n = el.valueAsNumber;
  if (!Number.isFinite(n) || n < Number(el.min) || n > Number(el.max)) {
    el.focus();
    throw Error(el.parentNode.firstChild.textContent + ' 应在 ' + el.min + ' 至 ' + el.max + ' 之间');
  }
  return n;
};
async function working(id, action) {
  const b = $(id);
  if (!b || b.disabled) return;
  b.disabled = true;
  b.setAttribute('aria-busy', 'true');
  try {
    return await action();
  } finally {
    b.disabled = false;
    b.removeAttribute('aria-busy');
  }
}
function deskLinks(project, id) {
  $('deskProject').textContent = project == null ? '全部项目' : proj(project);
  $('navLibrary').href = $('backLibrary').href = libraryURL(id, project);
  $('navMusic').href = address('music', { project, item: deskPage === 'music' ? id : undefined });
  $('navReview').href = address('review', { project });
  $('navMix').href = address('mix', { project, item: id });
  $('navDelivery').href = address('delivery', { project, item: id });
  document
    .querySelectorAll('.deskNav a')
    .forEach((a) => a.classList.toggle('active', a.pathname === location.pathname));
}
function deskEmpty(title, help) {
  view.innerHTML = `<div class="card deskEmpty">${icon('wave')}<h2>${esc(title)}</h2><p>${esc(help)}</p><a class="button primary" href="/">回到素材库</a></div>`;
}
function keyReady(e) {
  return (
    !panel.open &&
    !e.altKey &&
    !e.ctrlKey &&
    !e.metaKey &&
    !e.repeat &&
    !['INPUT', 'TEXTAREA', 'SELECT'].includes(e.target.tagName)
  );
}
function localValue(name, fallback) {
  try {
    return JSON.parse(localStorage.getItem(storageKey(name)) ?? 'null') ?? fallback;
  } catch {
    return fallback;
  }
}
function peaksSVG(peaks, color = 'currentColor', from = 0, to = 1) {
  const list = peaks.slice(Math.max(0, Math.floor(from * peaks.length)), Math.ceil(to * peaks.length));
  const width = Math.max(1, list.length);
  const path = list
    .map((v, i) => {
      const h = Math.max(0.5, Math.min(19, Number(v) * 20));
      return 'M' + (i + 0.5) + ' ' + fmt(20 - h, 1) + 'v' + fmt(h * 2, 1);
    })
    .join('');
  return `<svg class="bars" preserveAspectRatio="none" viewBox="0 0 ${width} 40" aria-hidden="true"><path fill="none" stroke="${color}" stroke-width="0.75" d="${path}"/></svg>`;
}
async function assetPicker(project, chooseAsset, title = '选择原声') {
  modal(
    title,
    `<input type="search" id="pickQuery" autocomplete="off" placeholder="按名称、提示词或种子搜索"><div class="hrow sub"><span id="pickCount"></span><span class="spacer"></span><button id="pickPrev">上一页</button><button id="pickNext">下一页</button></div><div id="picker"></div>`
  );
  $('pickQuery').focus();
  let token = 0,
    start = 0,
    deb;
  async function list() {
    const i = ++token;
    const result = await api(
      address('api/items', { project, q: $('pickQuery').value, limit: 24, offset: start }).slice(5)
    );
    if (i !== token || !panel.open || !$('picker')) return;
    $('pickPrev').disabled = start === 0;
    $('pickNext').disabled = start + 24 >= result.total;
    $('pickCount').textContent =
      `${start + Number(result.total > 0)}–${start + result.items.length} / ${result.total}`;
    $('picker').innerHTML =
      result.items
        .map(
          (r) =>
            `<button class="pickLine"><strong>${esc(r.title)}</strong><span>${esc(kinds[r.type])} · ${fmt(r.duration)} s</span>${icon('plus')}</button>`
        )
        .join('') || '<p class="sub">未找到匹配的原声。</p>';
    each(body, '.pickLine', async (b, i) => {
      await chooseAsset(result.items[i]);
      panel.close();
    });
  }
  $('pickQuery').oninput = () => {
    start = 0;
    clearTimeout(deb);
    token++;
    deb = setTimeout(
      safe(() => panel.open && $('picker') && list()),
      160
    );
  };
  click('pickPrev', () => {
    start -= 24;
    return list();
  });
  click('pickNext', () => {
    start += 24;
    return list();
  });
  await list();
}
(async () => {
  state = await api('summary');
  const project = qp.has('project') ? qp.get('project') : undefined;
  deskLinks(project, qp.get('item'));
  const screens = { mix: mixDesk, music: musicDesk, review: reviewDesk, delivery: deliveryDesk };
  document.title =
    { mix: '合成台', music: '配乐台', review: '视频复听', delivery: '批量交付' }[deskPage] + ' · SoundBench';
  await screens[deskPage](project, qp.get('item'));
})().catch((e) => deskEmpty('无法打开工作区', e.message));
