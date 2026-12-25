'use strict';

const assessmentLabels = {
  closest: '接近原声',
  other: '其他更近',
  close: '差距较小',
  drift: '偏离样声',
  shared: '共用样声',
  short: '语音较短',
  alone: '仅有基准',
  preset: '预设音色',
  quiet: '有效语音不足',
};

const needsListening = (r) => r.early_burst || !['closest', 'preset'].includes(r.status);
function assessmentSummary(r) {
  const parts = (r.segments || []).flatMap((p, i) => (needsListening(p) ? [i + 1] : []));
  return (
    (r.early_burst ? '检查开头' : assessmentLabels[r.status]) +
    (parts.length ? ' · 第 ' + parts.join('、') + ' 段需复听' : '')
  );
}

function mountAssessment(host, scope, list = null) {
  const isBatch = !!list;
  const holder = document.createElement('div');
  host.replaceChildren(holder);
  const current = () => holder.isConnected && scope.project === project;
  const marked = (r) => needsListening(r) || r.segments?.some(needsListening);
  const detailFor = (r, plan, label) => {
    const refs = plan.references,
      own = refs[r.profile],
      peer = refs[r.nearest];
    const person = (v) => esc(v.name) + ' v' + v.version;
    const score = (v) => (v == null ? '—' : v.toFixed(4));
    const compare = (who, v, val) => `<div class="compareWho">
      <div class="vLine"><span>${who} · ${person(v)}</span><strong>${score(val)}</strong></div>
      ${referenceAudio(v.sample)}</div>`;
    const parts = (r.segments || [])
      .map((part, i) => {
        const near = refs[part.nearest];
        return (
          '<button class="plain small segmentScore ' +
          (needsListening(part) ? 'warn' : '') +
          '" data-scored-part="' +
          i +
          '">' +
          icon('play') +
          ' 第 ' +
          (i + 1) +
          ' 段 · ' +
          esc(assessmentSummary(part)) +
          (near ? ' · 差值 ' + score(part.gap) + ' / ' + esc(near.name) : '') +
          '</button>'
        );
      })
      .join('');
    return `<div class="scoreDetail" data-take="${r.id}">
      <div class="vLine"><b>${isBatch ? esc(label) + ' · ' + esc(assessmentLabels[r.status]) : esc(label)}</b>
      ${isBatch ? '<button type="button" class="plain small" data-dismiss>收起</button>' : ''}</div>
      ${
        r.status === 'preset'
          ? '<p>未绑定基准样声，不评分。</p>'
          : r.status === 'quiet'
            ? '<p>可用语音不足，请复听音量与停顿。</p>'
            : `<div class="scorePair">${compare('基准', own, r.score)}${peer ? compare('最近对照', peer, r.other_score) : ''}</div>
      <p>${peer ? '相似度差值 ' + (r.gap > 0 ? '+' : '') + score(r.gap) + ' · ' : ''}采样中非静音约 ${r.active_seconds.toFixed(2)} 秒</p>`
      }
      ${parts ? '<div class="segmentScores">' + parts + '</div>' : ''}
      ${r.early_burst ? '<p class="warn">开头可能有短促杂音，请复听第一个字之前的声音。</p>' : ''}
      ${isBatch ? `<div class="vLine"><button class="soft small" data-replay>试听候选</button><a target="_blank" rel="noopener" href="/voice?${esc(new URLSearchParams({ item: r.id }))}">查看台词与设置 ↗</a></div>` : ''}
    </div>`;
  };
  function present(record) {
    const { rows, plan } = record;
    const reviews = rows.filter(marked).length;
    holder.innerHTML = `<div class="scoreHeader"><b>声线对比</b>
    <span class="assessmentCount">${isBatch ? rows.length + ' 条 · ' + reviews + ' 条需复听' : esc(assessmentSummary(rows[0]))}</span>
    ${isBatch && reviews ? '<button class="plain small" data-filter aria-pressed="false">只看需复听</button>' : ''}
    <button type="button" class="plain small" data-report>下载报告</button></div>
    <div class="comparison"></div>
    <details class="scoreHelp"><summary>如何看分数</summary>
    <p>用本地 Base 模型对照角色原始样声和项目内其他固定角色。数值是余弦相似度，不代表身份概率或表演质量。</p>
    <p>差值等于基准分减去其他角色中的最高分。负值表示更像其他角色。差距小、偏离或依据不足时也建议复听。有效语音不足 0.8 秒时仅提示语音较短。超过 20 秒的录音取开头、中间和结尾各 6 秒。</p>
    <p>只用于选版参考，不会修改录音或自动改选。${esc(when(record.created))}</p></details>`;
    const focus = holder.querySelector('.comparison');
    holder.querySelector('[data-report]').onclick = () => {
      const a = document.createElement('a');
      a.href = URL.createObjectURL(
        new Blob([JSON.stringify(record, null, 2) + '\n'], { type: 'application/json' })
      );
      a.download = 'SoundBench-声线对比-' + record.id + '.json';
      a.click();
      setTimeout(() => URL.revokeObjectURL(a.href), 1000);
    };
    focus.onclick = safe(async (e) => {
      const play = e.target.closest('[data-scored-part]');
      if (!play) return;
      const index = Number(play.dataset.scoredPart);
      if (!isBatch) {
        $('takePanel')
          .querySelector('.cueList [data-index="' + index + '"]')
          ?.click();
        return;
      }
      const uid = play.closest('[data-take]').dataset.take;
      const part = rows.find((r) => r.id === uid).segments[index];
      const audio = $('batchPlayer');
      audio.pause();
      audio.src = '/api/audio/' + uid + '#t=' + part.start_frame / 24000 + ',' + part.end_frame / 24000;
      await audio.play();
    });
    if (!isBatch) {
      focus.innerHTML = detailFor(rows[0], plan, '与角色样声对照');
      return;
    }
    const byId = new Map(rows.map((r) => [r.id, r]));
    const clear = () => {
      focus.replaceChildren();
      list.querySelectorAll('[data-verdict]').forEach((n) => n.setAttribute('aria-pressed', 'false'));
    };
    const filter = holder.querySelector('[data-filter]');
    if (filter)
      filter.onclick = () => {
        const on = filter.getAttribute('aria-pressed') !== 'true';
        clear();
        filter.setAttribute('aria-pressed', String(on));
        filter.textContent = on ? '显示全部' : '只看需复听';
        list
          .querySelectorAll('.batchRow')
          .forEach((n) => (n.hidden = on && !n.querySelector('.needsReview')));
        list.scrollTop = 0;
      };
    for (const choose of list.querySelectorAll('[data-pick]')) {
      const r = byId.get(choose.dataset.pick);
      if (!r) continue;
      const wrap = choose.closest('.batchTake');
      const mark = document.createElement('button');
      mark.type = 'button';
      mark.dataset.verdict = r.status;
      mark.textContent = assessmentSummary(r);
      const title = choose.dataset.code + ' · ' + choose.textContent.trim();
      mark.setAttribute('aria-label', title + ' ' + mark.textContent + '，查看声线对比');
      mark.setAttribute('aria-pressed', 'false');
      mark.className = marked(r) ? 'needsReview' : '';
      mark.onclick = () => {
        const same = mark.getAttribute('aria-pressed') === 'true';
        clear();
        if (same) return;
        mark.setAttribute('aria-pressed', 'true');
        focus.innerHTML = detailFor(r, plan, title);
        focus.querySelector('[data-replay]').onclick = () => wrap.querySelector('[data-play]').click();
        focus.querySelector('[data-dismiss]').onclick = () => {
          clear();
          mark.focus();
        };
        focus.scrollIntoView({ block: 'nearest' });
      };
      wrap.append(mark);
    }
  }
  let token = 0;
  async function load(saved) {
    const request = ++token;
    if (!saved) holder.innerHTML = '<p class="scoreWait" role="status">正在本机对照样声…</p>';
    let reason = '';
    try {
      const result = await api('voices/assess', { ...scope, saved });
      if (!current() || token !== request) return;
      if (result.report) {
        present(result.report);
        return;
      }
    } catch (e) {
      if (!current() || token !== request) return;
      reason = e.message;
    }
    holder.innerHTML = `<div class="scoreHeader"><button class="soft small" data-assess>${icon('wave')}${isBatch ? '评估全部候选' : '评估声线'}</button><span>使用本机 Base 模型</span></div>
      ${reason ? '<p class="error">' + esc(reason) + '</p>' : ''}`;
    holder.querySelector('[data-assess]').onclick = () => load(false);
  }
  load(true);
}
