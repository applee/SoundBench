'use strict';
const scopeLabel = { read: '只读', generate: '指定项目生成', studio: '项目管理' };
const gatewayLocal = '127.0.0.1';
let studioInfo,
  secretTimer,
  loading = false;
const management = (action, data = {}) => api('agents', { ...data, action });
const tag = (label, style = '') => `<span class="agentTag ${style}">${esc(label)}</span>`;
const expiresAt = (stamp) =>
  new Date(stamp * 1000).toLocaleString('zh-CN', { dateStyle: 'medium', timeStyle: 'short', hour12: false });
const emptyState = (glyph, text) => `<div class="agentEmpty">${icon(glyph)}${esc(text)}</div>`;

const activityNames = {
  list_projects: '查看项目',
  list_models: '查询模型',
  list_voices: '查询声线',
  create_project: '新建项目',
  create_voice: '添加声线',
  search_assets: '检索素材',
  search_library: '跨库检索',
  get_asset: '查看素材',
  download_library: '跨库取件',
  download_asset: '取回音频',
  download_bundle: '打包素材',
  read_chunk: '传输文件',
  generate_sfx: '生成音效',
  generate_voice: '录制台词',
  generate_music: '生成配乐',
  batch_generate: '批量制作',
  retake_voice: '分句重录',
  mix_preview: '混音试听',
  list_jobs: '查看队列',
  get_job: '查看任务',
  retry_job: '重试任务',
  cancel_job: '取消任务',
};
function renderDevice(k) {
  const expired = k.expires * 1000 <= Date.now();
  const names =
    k.scope === 'studio' ? '已授权工作区内全部项目，可新建项目' : k.projects.join('、') || '跨库只读';
  const action = (k.last_action || '').replace(/^soundbench_/, '');
  const last = k.last_seen
    ? esc(expiresAt(k.last_seen)) + ' · ' + esc(activityNames[action] || action || '连接')
    : '暂无调用记录';
  const stateTag = k.paused
    ? tag('已暂停')
    : expired
      ? tag('已过期')
      : k.last_seen && Date.now() - k.last_seen * 1000 < 300000
        ? tag('近期活跃', 'live')
        : tag('已授权');
  return `<div class="deviceRow">
   ${icon('device')}
   <div>
     <div class="titleRow"><strong>${esc(k.label)}</strong>${tag(scopeLabel[k.scope], k.scope === 'read' ? '' : 'write')}${stateTag}</div>
     <div class="subLine">${esc(names)}${k.scope !== 'studio' && k.libraries.length && k.projects.length ? ' · 全库可读' : ''}</div>
     <div class="subLine"><span class="agentId">…${esc(k.id.slice(-6))}</span> · ${esc(expiresAt(k.expires))} 到期${k.scope === 'read' ? '' : ` · 排队 ${k.pending} / ${k.max_pending}`}</div>
     <div class="subLine recentCall">${icon('clock')}${last} · ${Number(k.calls) || 0} 次调用</div>
     <div class="deviceActions">
      <button class="small" data-rename="${esc(k.id)}">重命名</button>
      <button class="small" data-state="${esc(k.id)}">${k.paused ? '恢复' : '暂停'}</button>
      <button class="small" data-renew="${esc(k.id)}" ${k.paused || !studioInfo.active ? 'disabled' : ''}>续期</button>
      <button class="danger small" data-revoke="${esc(k.id)}">撤销</button>
     </div>
   </div>
 </div>`;
}
function clockPair() {
  const left = Math.max(0, Math.ceil((studioInfo?.pairing?.until || 0) - Date.now() / 1000));
  $('countdown').textContent = left
    ? `剩余 ${Math.floor(left / 60)}:${String(left % 60).padStart(2, '0')}`
    : '已到期';
}
function renderPair(data) {
  const open = data.active && data.pairing?.until > Date.now() / 1000;
  $('pairCard').hidden = !open;
  $('pairOpen').disabled = !data.active || open;
  $('pairHint').textContent = !data.active
    ? '请先启动 MCP 服务，也可以手动为本机 stdio 发放密钥。'
    : open
      ? '请在上方核对配对码。配对结束后，已授权的设备仍可使用。'
      : '每台设备独立授权。下方显示最近的请求和累计工具调用。';
  clockPair();
  const html = open
    ? data.pairing.requests
        .map(
          (r) => `<div class="requestRow">
    <div><strong>${esc(r.label)}</strong><p>${r.renew_id ? '申请续期' : '申请首次接入'}</p></div>
    <code>${esc(r.code)}</code>
    <div><button class="small" data-deny="${esc(r.code)}">拒绝</button>
    <button class="primary" data-review="${esc(r.code)}">核对授权</button></div></div>`
        )
        .join('') || '<div class="pairWaiting">等待开发机发起请求…</div>'
    : '';
  if ($('requestList').innerHTML !== html) $('requestList').innerHTML = html;
}
function renderLibrary(l) {
  const active = l.id === 'current';
  return `<div class="sourceRow">
   ${icon(active ? 'drive' : 'folder')}
   <div>
    <div class="titleRow"><strong>${esc(l.label)}</strong>${!l.available ? tag('未连接') : l.writable ? tag('可制作', 'live') : tag(l.port ? '制作已停' : '只读')}</div>
    <div class="subLine">${esc(l.available ? l.projects.join('、') || '还没有项目' : '请检查工作区和外置盘')}</div>
   </div>
   ${active ? '' : `<button class="small" data-detach="${esc(l.id)}">移除</button>`}
 </div>`;
}
function renderJob(j) {
  const labels = { queued: '等待中', running: '处理中', error: '失败', cancelled: '已取消', done: '已完成' };
  const name = studioInfo.keys.find((k) => k.id === j.client)?.label || '设备 …' + j.client.slice(-6);
  return `<div class="jobRow"><div><strong>${esc(j.title)}</strong>
   <div class="subLine">${esc(j.project)} · ${esc(name)} · ${j.done} / ${j.count}</div></div>
   ${tag(labels[j.status] || j.status, j.status === 'done' ? 'live' : '')}
   ${['running', 'queued'].includes(j.status) ? `<button class="danger small" data-cancel="${esc(j.id)}">取消</button>` : ''}</div>`;
}
async function refresh() {
  const data = await api('agents');
  studioInfo = data;
  const { active, available, tls, keys, libraries, recent } = data;
  renderPair(data);
  const lan = data.host !== gatewayLocal;
  $('agentError').hidden = true;
  document.querySelector('.endpointCard').classList.toggle('running', active);
  $('transportState').textContent = active
    ? lan
      ? '局域网已开启'
      : '本机已开启'
    : available
      ? '网络已关闭'
      : '待安装';
  $('transportHint').textContent = active
    ? `${data.tools} 个主机工具，按设备权限提供。${data.discovery ? 'Bonjour 自动发现已开启。' : ''}`
    : available
      ? '可通过 stdio 在本机使用。跨机器访问需要启动网络服务。'
      : '在外置盘安装可选 MCP 依赖后即可使用。';
  $('endpointRow').hidden = $('getKit').hidden = !active;
  $('endpoint').textContent = active ? data.url : '';
  $('transportType').textContent = tls ? 'HTTPS' : 'HTTP · 本机';
  $('toggleGateway').disabled = !available;
  $('toggleGateway').className = active ? 'soft danger' : 'primary';
  $('toggleGateway').innerHTML = active ? '停止服务' : icon('play') + '启动服务';
  $('newKey').disabled = $('addLibrary').disabled = false;
  $('keyCount').textContent = keys.length;
  $('libraryCount').textContent = libraries.length;
  $('pendingCount').textContent = `${data.pending} 进行中`;
  $('deviceList').innerHTML = keys.length
    ? keys.map(renderDevice).join('')
    : emptyState('device', '还没有获授权的设备');
  $('libraryList').innerHTML = libraries.map(renderLibrary).join('');
  $('agentJobs').innerHTML = recent.length
    ? recent.map(renderJob).join('')
    : emptyState('wave', '暂无智能体任务');
}
async function reload() {
  if (loading) return;
  loading = true;
  try {
    await refresh();
  } catch (e) {
    $('agentError').textContent = e.message;
    $('agentError').hidden = false;
  } finally {
    loading = false;
  }
}
function submitButton(id, fn) {
  click(id, async () => {
    const button = $(id);
    if (button.disabled) return;
    button.disabled = true;
    try {
      await fn();
    } finally {
      button.disabled = false;
    }
  });
}
function confirmAction(title, message, label, id, fn) {
  modal(title, `<p>${esc(message)}</p><button class="primary" id="${id}">${label}</button>`);
  submitButton(id, async () => {
    await fn();
    panel.close();
    await reload();
  });
}
async function copyText(text) {
  try {
    await navigator.clipboard.writeText(text);
    toast('已复制');
  } catch {
    throw Error('剪贴板不可用，请选中文字后手动复制');
  }
}
function offerDownload(name, data) {
  const a = document.createElement('a');
  a.href = URL.createObjectURL(new Blob([data], { type: 'application/octet-stream' }));
  a.download = name;
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 5000);
}
function manageGateway() {
  if (studioInfo.active) {
    confirmAction(
      '停止 MCP 服务',
      '其他设备将无法发起请求。已提交的任务继续执行，本机工作台和 stdio 不受影响。',
      '停止网络服务',
      'stopGateway',
      () => management('stop')
    );
    return;
  }
  modal(
    '启动 MCP 服务',
    `
  <label>连接方式<select id="networkMode"><option value="local">仅本机 · 可通过 SSH 转发</option><option value="lan">局域网 · HTTPS</option></select></label>
  <label id="hostLabel" hidden>本机内网 IPv4 地址<input type="text" id="lanHost" autocomplete="off" placeholder="例如 192.168.1.20"></label>
  <label>独立端口<input type="number" min="1024" max="65535" id="serverPort" value="${studioInfo.default_port}"></label>
  <label class="agentCheck" id="discoveryLabel" hidden><input type="checkbox" id="discovery">在此局域网发布 Bonjour 发现信息（macOS）</label>
  <p id="startHint">只监听 127.0.0.1，其他电脑需转发相同端口。</p>
  <button class="primary" id="startGateway">启动服务</button>`
  );
  $('networkMode').onchange = () => {
    const lan = $('networkMode').value === 'lan';
    $('hostLabel').hidden = $('discoveryLabel').hidden = !lan;
    $('startHint').textContent = lan
      ? '将创建或复用这个 IP 的专用证书。持有密钥的设备可以通过局域网访问，请确认设备和网络可信。'
      : '只监听 127.0.0.1，其他电脑需转发相同端口。';
  };
  submitButton('startGateway', async () => {
    const lan = $('networkMode').value === 'lan';
    const host = lan ? $('lanHost').value.trim() : gatewayLocal;
    if (lan && (!host || host === gatewayLocal)) throw Error('请填写本机内网 IP 地址');
    $('message').textContent = '正在启动…';
    await management('start', {
      host,
      port: Number($('serverPort').value),
      self_signed: lan,
      discovery: lan && $('discovery').checked,
    });
    panel.close();
    await reload();
  });
}
function showSecret(data) {
  modal(
    '保存设备密钥',
    `<p>${esc(data.label)} · ${esc(scopeLabel[data.scope])} · ${esc(expiresAt(data.expires))} 到期</p>
 <div class="agentWarn">密钥仅显示一次。请通过安全渠道单独传给目标设备，勿粘贴到对话、源码或工单中。</div>
 <textarea id="secret" class="agentSecret" readonly rows="2" spellcheck="false" autocomplete="off" aria-label="本次密钥"></textarea>
 <div class="copyRow"><button id="saveSecret" class="soft">${icon('save')}保存密钥文件</button>
 <button id="copySecret" class="soft">${icon('copy')}复制密钥</button></div>
 <p>窗口将在 2 分钟后关闭。手动保存后，请确保只有当前用户可以读取文件。</p>
 <button id="doneKey" class="primary">已保存，关闭</button>`
  );
  $('secret').value = data.token;
  click('copySecret', () => copyText($('secret').value));
  click('saveSecret', () => offerDownload('soundbench.token', $('secret').value + '\n'));
  click('doneKey', () => panel.close());
  secretTimer = setTimeout(() => {
    if ($('secret')) panel.close();
  }, 120000);
}
panel.addEventListener('close', () => {
  clearTimeout(secretTimer);
  if ($('secret')) $('secret').value = '';
  body.replaceChildren();
});
function newKey(request = null) {
  const projects = studioInfo.projects;
  modal(
    request ? '核对并授权开发机' : '新建设备密钥',
    `
  ${request ? `<div class="checkCode">核对开发机上显示的短码 <strong>${esc(request.code)}</strong></div>` : ''}
  <label>设备名称<input type="text" id="keyLabel" maxlength="48" placeholder="例如 书房开发机" autocomplete="off"></label>
  <label>访问权限<select id="keyScope"><option value="read">只读 · 查询与下载</option><option value="generate">指定项目生成</option><option value="studio">项目管理 · 新建及使用已有项目</option></select></label>
  <div id="keyProjects">
   <div id="checkList" class="agentChecks">${projects.map((p, i) => `<label class="agentCheck"><input name="grant" type="checkbox" value="${i}" ${projects.length === 1 ? 'checked' : ''}>${esc(p)}</label>`).join('') || '<p>暂时没有具名项目</p>'}</div>
   <label class="agentCheck"><input type="checkbox" id="allAssets">可查找和下载登记库中的全部素材</label>
  </div>
  <p id="scopeHint"></p>
  <div class="fields">
    <label>有效期<select id="keyHours"><option value="24">24 小时</option><option value="168">7 天</option><option value="720">30 天</option><option value="2160">90 天</option><option value="8760">365 天</option></select></label>
    <label id="capacityLabel" hidden>本库排队上限<input id="capacity" type="number" min="1" max="8" value="4"></label>
  </div>
  <button class="primary" id="createKey">${request ? '短码一致，批准配对' : '创建设备密钥'}</button>`
  );
  const sync = () => {
    const mode = $('keyScope').value;
    $('capacityLabel').hidden = mode === 'read';
    $('keyProjects').hidden = mode === 'studio';
    $('scopeHint').textContent =
      mode === 'studio'
        ? '可下载当前登记库中的所有素材，包括未分项目的素材。可在已接入的制作工作区新建项目，也可在现有或后续新增的项目中添加预设声线和生成音频。'
        : mode === 'generate'
          ? '仅可在勾选的项目生成素材。可额外允许跨库查询和下载。'
          : '可查询和下载勾选项目的原始音频。勾选全部素材后还可跨库读取，包含未分项目的素材。';
  };
  $('keyScope').onchange = sync;
  sync();
  if (request) {
    $('keyLabel').value = request.label;
    $('keyHours').value = '720';
  }
  $('keyLabel').focus();
  submitButton('createKey', async () => {
    const mode = $('keyScope').value;
    const selected =
      mode === 'studio'
        ? []
        : [...body.querySelectorAll('input[name=grant]:checked')].map((el) => projects[Number(el.value)]);
    const result = await management(request ? 'pair_approve' : 'issue', {
      ...(request ? { code: request.code } : {}),
      label: $('keyLabel').value.trim(),
      projects: selected,
      scope: mode,
      hours: Number($('keyHours').value),
      max_pending: mode === 'read' ? 4 : Number($('capacity').value),
      all_assets: $('allAssets').checked,
    });
    if (request) {
      panel.close();
      toast('已批准，请等待开发机领取授权后再结束配对');
    } else showSecret(result);
    await reload();
  });
}
function addLibrary() {
  modal(
    '接入其他工作区',
    `<label>显示名称<input type="text" id="folderLabel" maxlength="48" placeholder="例如 角色配音"></label>
   <label>工作区绝对路径<input type="text" id="folderPath" placeholder="含 workspace.json 的目录"></label>
   <label>本机工作台端口（可选）<input id="folderPort" type="number" placeholder="仅检索时留空"></label>
   <p>留空端口时只读取素材。指定运行中的本机工作台端口后，新的项目管理密钥还能在这里创建项目和生成音频。</p>
   <button class="primary" id="attachLibrary">接入工作区</button>`
  );
  submitButton('attachLibrary', async () => {
    await management('attach', {
      label: $('folderLabel').value.trim(),
      path: $('folderPath').value.trim(),
      port: Number($('folderPort').value) || null,
    });
    panel.close();
    await reload();
  });
}
click('agentHelp', () =>
  modal(
    '接入指南',
    `
 <h3>局域网 HTTPS</h3>
 <p>启动服务时选择局域网，填这台电脑的局域网 IP。下载接入包并点击「添加开发机」。开发机解压后运行 <code>python3 soundbench_client.py install</code>，核对两端短码后批准。续期在安装命令后加 <code>--renew</code>。旧客户端仍支持手动发钥。</p><h3>项目绑定</h3><p>在开发机运行 <code>python3 soundbench_client.py bind 游戏仓库路径 --project 项目名</code>，确认输出目录后让 Codex 取件。可选的自动发现只在可信局域网使用，切换后请更新接入包。</p>
 <h3>SSH 隧道</h3><p>仅启动本机服务，保持两端端口相同。只转发 MCP 端口。把下方的用户和主机名换成实际值。</p>
 <code>ssh -N -L 127.0.0.1:${studioInfo?.port}:127.0.0.1:${studioInfo?.port} user@host</code>
 <h3>本机 stdio</h3><p>使用 <code>./soundbench mcp stdio --token-file 密钥路径</code>，无须开启网络服务。</p>
 <h3>安装可选依赖</h3><p>在数据盘的 <code>.mcp-venv</code> 环境安装 <code>requirements-mcp.txt</code>。详见仓库中的 <code>docs/agents.md</code>。</p>`
  )
);
click('toggleGateway', manageGateway);
click('newKey', () => newKey());
click('addLibrary', addLibrary);
click('copyEndpoint', () => copyText(studioInfo.url));
click('copySetup', () => copyText('python3 soundbench_client.py install'));
click('refreshAgents', reload);
click('getKit', async () => {
  const result = await management('kit');
  const raw = Uint8Array.from(atob(result.data), (c) => c.charCodeAt(0));
  offerDownload('SoundBench-Client.zip', raw);
  toast('已下载接入包。开发机准备好后请点击「添加开发机」。');
});
async function startPairing() {
  await management('pair_open');
  await reload();
  $('pairCard').scrollIntoView({ block: 'nearest' });
}
click('pairOpen', startPairing);
click('pairClose', () =>
  confirmAction(
    '结束本次配对',
    '待审核或尚未领取的申请将失效，已完成配对的设备不受影响。',
    '结束配对',
    'finishPair',
    () => management('pair_close')
  )
);
function renewRequest(r) {
  const old = studioInfo.keys.find((k) => k.id === r.renew_id);
  if (!old) throw Error('原设备已被撤销');
  modal(
    '续期并更换凭据',
    `<div class="checkCode">请核对短码 <strong>${esc(r.code)}</strong></div>
    <p>${esc(old.label)} · …${esc(old.id.slice(-6))} · ${esc(scopeLabel[old.scope])}</p>
    <p>原授权范围和任务归属保持不变。新凭据领取后，旧凭据失效。</p>
    <label>有效期<select id="renewDays"><option value="24">24 小时</option><option value="168">7 天</option><option value="720" selected>30 天</option><option value="2160">90 天</option></select></label>
    <button class="primary" id="confirmRenew">短码一致，批准续期</button>`
  );
  submitButton('confirmRenew', async () => {
    await management('pair_approve', { code: r.code, id: old.id, hours: Number($('renewDays').value) });
    panel.close();
    toast('已批准续期，请等待开发机领取凭据');
    await reload();
  });
}
$('requestList').onclick = (e) => {
  const button = e.target.closest('button');
  if (!button) return;
  const r = studioInfo.pairing.requests.find(
    (row) => row.code === (button.dataset.deny || button.dataset.review)
  );
  if (!r) return;
  if (button.dataset.deny)
    confirmAction('拒绝配对', `拒绝「${r.label}」的配对请求 ${r.code}？`, '拒绝', 'denyPair', () =>
      management('pair_deny', { code: r.code })
    );
  else if (r.renew_id) {
    try {
      renewRequest(r);
    } catch (error) {
      report(error);
    }
  } else newKey(r);
};
$('deviceList').onclick = (e) => {
  const target = e.target.closest('button')?.dataset;
  if (!target) return;
  const k = studioInfo.keys.find((row) =>
    [target.rename, target.state, target.renew, target.revoke].includes(row.id)
  );
  if (!k) return;
  if (target.rename) {
    modal(
      '设备名称',
      '<label>名称<input id="newLabel" maxlength="48" autocomplete="off"></label><button class="primary" id="saveLabel">保存</button>'
    );
    $('newLabel').value = k.label;
    submitButton('saveLabel', async () => {
      await management('rename', { id: k.id, label: $('newLabel').value.trim() });
      panel.close();
      await reload();
    });
    return;
  }
  if (target.renew) {
    confirmAction(
      '设备续期',
      `请在「${k.label}」运行原安装命令并加上 --renew。收到申请后，在这里核对短码。续期需要原凭据。`,
      '开放 5 分钟配对',
      'startRenew',
      startPairing
    );
    return;
  }
  if (target.state) {
    const title = k.paused ? '恢复' : '暂停';
    confirmAction(
      title + '设备',
      `${title}「${k.label}」的访问权限，不改变任务归属或有效期。已提交的任务仍会继续。`,
      title,
      'togglePause',
      () => management(k.paused ? 'resume' : 'pause', { id: k.id })
    );
    return;
  }
  confirmAction(
    '撤销设备密钥',
    `「${k.label}」将失去查询、下载和提交权限。已提交的任务会继续执行。`,
    '确认撤销',
    'confirmRevoke',
    () => management('revoke', { id: k.id })
  );
};
$('libraryList').onclick = (e) => {
  const l = studioInfo.libraries.find((r) => r.id === e.target.closest('[data-detach]')?.dataset.detach);
  if (l)
    confirmAction(
      '移除工作区连接',
      `将从智能体列表移除「${l.label}」，原始音频和所有制作记录仍在原位。`,
      '移除连接',
      'confirmDetach',
      () => management('detach', { id: l.id })
    );
};
$('agentJobs').onclick = (e) => {
  const j = studioInfo.recent.find((r) => r.id === e.target.closest('[data-cancel]')?.dataset.cancel);
  if (j)
    confirmAction(
      '取消生成任务',
      `将停止「${j.title}」，已完成的素材会保留。`,
      '取消生成',
      'cancelRemoteJob',
      () => api('cancel', { id: j.id })
    );
};
async function initAgents() {
  try {
    state.instance = (await api('ping')).instance;
    await reload();
  } catch (e) {
    $('agentError').textContent = e.message;
    $('agentError').hidden = false;
    return;
  }
  setInterval(() => {
    if (!document.hidden && !panel.open) reload();
  }, 8000);
  setInterval(() => {
    if (document.hidden || $('pairCard').hidden) return;
    clockPair();
    if (!panel.open) reload();
  }, 2000);
}
initAgents();
