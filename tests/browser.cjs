// Optional UI integration test. Chrome + playwright-core. Never touches a running workspace.
const assert = require('node:assert/strict');
const { execFileSync } = require('node:child_process');
const fs = require('node:fs');
const path = require('node:path');
const net = require('node:net');
const os = require('node:os');
const { chromium } = require('playwright-core');
const cwd = path.join(__dirname, '..');
const root = fs.mkdtempSync(path.join(os.tmpdir(), 'sb-browser-'));
const data = path.join(root, 'demo');
const python = process.env.SOUNDBENCH_PYTHON || 'python3';
const env = {
  ...process.env,
  SOUNDBENCH_HOME: path.join(data, 'workspace'),
  SOUNDBENCH_DATA: data,
  SOUNDBENCH_PYTHON: python,
  SOUNDBENCH_MODELS: path.join(data, 'none'),
};
const run = (cmd, ...args) => execFileSync(cmd, args, { env, cwd, encoding: 'utf8', timeout: 30000 });
const server = net.createServer();
async function test() {
  await new Promise((resolve) => server.listen(0, '127.0.0.1', resolve));
  env.SOUNDBENCH_PORT = String(server.address().port);
  await new Promise((resolve) => server.close(resolve));
  run(python, '-B', '-m', 'tests.prepare_browser', data);
  run('./service', 'start');
  let browser;
  try {
    const url = 'http://127.0.0.1:' + env.SOUNDBENCH_PORT + '/';
    browser = await chromium.launch({ executablePath: process.env.CHROME_PATH, headless: true });
    const page = await browser.newPage({ viewport: { width: 1366, height: 850 } });
    const errors = [],
      requests = [];
    page.setDefaultTimeout(5000);
    page.on('pageerror', (e) => errors.push(e.message));
    page.on('request', (r) => requests.push(r.url()));
    await page.goto(url);
    const $ = (s) => page.locator(s);
    const titled = (title) =>
      page.waitForFunction((t) => document.getElementById('title').textContent === t, title);
    const resultCount = (n) =>
      page.waitForFunction((n) => document.querySelectorAll('#rows .row').length === n, n);
    const query = async (q, n) => {
      await $('#search').fill(q);
      await resultCount(n);
    };
    await resultCount(50);
    await titled('落石 · 成品');
    assert.equal(
      requests.some((u) => u.includes('/api/state')),
      false
    );
    assert.equal(await $('#rows .row').count(), 50);
    const scope = await $('#scope').textContent();
    await $('#scope').evaluate((node) => {
      node.textContent = '很长的项目名称用来检查配音台入口与项目切换按钮是否重叠';
    });
    for (const width of [1440, 1120, 986, 851, 1600]) {
      await page.setViewportSize({ width, height: 850 });
      const fits = await page.evaluate(() => {
        const box = (s) => document.querySelector(s).getBoundingClientRect();
        return (
          box('#projects').right <= box('.head nav').left &&
          box('.head nav').right <= box('.tools').left &&
          box('.tools').right <= innerWidth &&
          document.documentElement.scrollWidth <= innerWidth
        );
      });
      assert(fits, 'header ' + width);
    }
    await $('#scope').evaluate((node, value) => (node.textContent = value), scope);
    await page.setViewportSize({ width: 1366, height: 850 });
    await $('#next').click();
    await resultCount(2);
    await $('#prev').click();
    await resultCount(50);
    await query('落石', 2);
    await $('#rows .row').first().click();
    await titled('落石 · 成品');
    await $('[data-link]').first().click();
    await titled('落石 · 单层');
    assert.match(await $('#inspector').textContent(), /A dry isolated stone/);
    await $('#previousAsset').click();
    await titled('落石 · 成品');
    await $('#eventTab').click();
    await $('[data-event]').first().click();
    await resultCount(1);
    assert.equal(await $('#clipId').inputValue(), 's09');
    assert.equal(await $('#at').inputValue(), '1.95');
    await $('#libraryMode').click();
    await query('512', 1);
    await titled('落石 · 单层');
    await $('#noteTab').click();
    await $('#tags').fill('道具，测试');
    await $('#notes').fill('<em>保留文字</em>');
    await $('#saveNote').click();
    await page.waitForFunction(() => document.querySelector('#toast').textContent.includes('标注已保存'));
    await $('#start').fill('0.1');
    await $('#start').press('Tab');
    await $('#saveEdit').click();
    await page.waitForFunction(() => document.querySelector('#toast').textContent.includes('剪辑已保存'));
    await $('#projects').click();
    await $('[data-proj]').filter({ hasText: '巡演' }).click();
    await page.waitForFunction(() => document.getElementById('gain').value === '-6');
    assert.equal(await $('#start').inputValue(), '0.000');
    await $('#export').click();
    await $('#saveAudio').click();
    await $('#locate').waitFor();
    await $('#close').click();
    await $('#projects').click();
    await $('[data-proj]').filter({ hasText: '舞台' }).click();
    await query('道具', 1);
    await titled('落石 · 单层');
    assert.equal(await $('#start').inputValue(), '0.100');
    await $('#noteTab').click();
    assert.equal(await $('#notes').inputValue(), '<em>保留文字</em>');
    await $('#history').click();
    await $('[data-restore]').first().click();
    await page.waitForFunction(() => document.getElementById('gain').value === '-6');
    assert.match(await $('#trail').textContent(), /巡演/);
    await $('#projects').click();
    await $('[data-proj]').filter({ hasText: '舞台' }).click();
    await query('道具', 1);
    await titled('落石 · 单层');
    assert.equal(await $('#start').inputValue(), '0.100');
    await $('#compare').click();
    await query('候选 01', 1);
    await $('#rows .row').filter({ hasText: '候选 01' }).click();
    await titled('候选 01');
    await $('[data-ab="0"]').click();
    await titled('落石 · 单层');
    await $('#quitAB').click();
    await $('#export').click();
    await $('#saveAudio').click();
    await $('#locate').waitFor();
    await $('#close').click();
    await $('#createMode').click();
    assert.equal(await $('#create').isDisabled(), true);
    await $('#taskMusic').click();
    assert.equal(await $('#chooseModel option').count(), 2);
    assert.equal(await $('#duration').getAttribute('max'), '120');
    assert.equal(await $('#create').isDisabled(), true);
    await $('#presets button').first().click();
    assert.equal(await $('#duration').inputValue(), '96');
    await $('#taskSfx').click();
    assert.equal(await $('#duration').inputValue(), '3');
    await $('#taskMusic').click();
    assert.equal(await $('#tempo').inputValue(), '80');
    await $('#libraryMode').click();
    await $('#files').setInputFiles(path.join(data, 'tone.wav'));
    await titled('tone');
    await $('#fav').click();
    await $('#favorites').click();
    await resultCount(1);
    await page.setViewportSize({ width: 390, height: 844 });
    await page.reload();
    await $('#search').waitFor();
    await query('落石', 2);
    await $('#rows .row').first().click();
    await titled('落石 · 成品');
    await $('#eventTab').click();
    assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
    await page.setViewportSize({ width: 1440, height: 900 });
    await $('#openMix').click();
    await $('#addLayer').click();
    await $('[data-instrument="body"]').click();
    await page.waitForFunction(() => document.querySelectorAll('.layerRow').length === 2);
    await $('#layerGain').fill('-8');
    await $('#layerGain').press('Tab');
    await $('#mixPlay').click();
    await page.waitForFunction(() => document.getElementById('mixPlay')?.dataset.playing === 'true');
    await $('#mixNote').fill('second hit');
    await $('#saveVersion').click();
    await $('#approveVersion').click();
    await page.waitForFunction(() => document.querySelector('[data-chosen="yes"]')?.dataset.v?.length === 20);
    await page.waitForFunction(() => document.querySelector('[data-chosen="yes"]'));
    await page.reload();
    await page.waitForFunction(() => document.querySelectorAll('.layerRow').length === 2);
    assert.match(await $('#versions').textContent(), /second hit/);
    await $('#goPack').click();
    await $('#checkPack').click();
    await $('#commitPack').click();
    await $('#packDone').waitFor();
    assert.match(await $('#packDone').textContent(), /已交付/);
    await $('#navReview').click();
    await $('#addReel').click();
    await $('#videoFile').setInputFiles({
      name: 'mock.mp4',
      mimeType: 'video/mp4',
      buffer: Buffer.from('000000186674797069736f6d', 'hex'),
    });
    await $('#reelKey').fill('s09');
    await $('#trackFiles').setInputFiles(path.join(data, 'tone.wav'));
    await $('#uploadReel').click();
    await page.waitForSelector('[data-hit]');
    await $('#opinion').fill('more tail');
    await $('#reviseReel').click();
    await page.waitForFunction(() => document.querySelector('#opinions')?.textContent.includes('more tail'));
    await page.setViewportSize({ width: 390, height: 844 });
    assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
    await page.goto(url + '?usage=music');
    await $('#files').setInputFiles(path.join(data, 'tone.wav'));
    await $('#openMusic').click();
    await $('#scoreCanvas').waitFor();
    await $('#loopStart').fill('0.1');
    await $('#loopEnd').fill('0.4');
    await $('#crossfade').fill('40');
    await $('#scoreNote').fill('cut 1');
    await $('#saveCue').click();
    await page.waitForFunction(() => document.querySelector('#cueState')?.textContent.includes('已保存'));
    await page.reload();
    await $('#scoreCanvas').waitFor();
    assert.equal(await $('#scoreNote').inputValue(), 'cut 1');
    await $('#previewSeam').click();
    await page.waitForFunction(() => document.querySelector('#scorePlay')?.dataset.playing === 'true');
    await $('#scorePlay').click();
    await $('#exportCue').click();
    await page.waitForFunction(() => document.querySelectorAll('#musicExports a[download]').length === 3);
    assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
    // A focus refresh during the first inventory request must not discard the deep link.
    const musicUrl = url + '?project=' + encodeURIComponent('舞台') + '&create=music';
    const modelsUrl = /\/api\/models\?/;
    await page.route(
      modelsUrl,
      async (route) => {
        await page.evaluate(() => window.dispatchEvent(new Event('focus')));
        await route.continue();
      },
      { times: 1 }
    );
    await page.goto(musicUrl);
    await $('#taskMusic[aria-pressed="true"]').waitFor();
    await resultCount(50);
    assert.equal(await $('#dest').inputValue(), '舞台');
    // A transient model error must not block the asset list or leave a stale picker.
    await page.route(modelsUrl, (route) => route.fulfill({ status: 503, json: { error: 'retry' } }), {
      times: 1,
    });
    await page.goto(musicUrl);
    await $('#taskMusic[aria-pressed="true"]').waitFor();
    await resultCount(50);
    await page.waitForFunction(() => document.getElementById('chooseModel').options.length === 2);
    assert.equal(await $('#create').isDisabled(), true);
    await $('#engine').click();
    await page.waitForSelector('[data-model="medium"]');
    assert.equal(await $('[data-model]').count(), 7);
    assert.equal(
      await $('#backStudio')
        .getAttribute('href')
        .then((h) => new URL(h, url).searchParams.get('project')),
      '舞台'
    );
    await $('[data-model="small-music"]').click();
    await $('#downloadModel').click();
    await $('#confirmInstall').waitFor();
    assert.match(await $('#body').textContent(), /预计下载/);
    assert.match(await $('#body').textContent(), /Small Music/);
    assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
    await $('#close').click();
    assert(!fs.existsSync(env.SOUNDBENCH_MODELS));
    await $('#offlineModel').click();
    await $('#sourcePath').fill(data);
    await $('#previewOffline').click();
    await page.waitForFunction(() => document.querySelector('#message.error')?.textContent.includes('缺少'));
    await $('#close').click();
    await $('#storage').click();
    await $('#storagePath').fill(data);
    await $('#saveStorage').click();
    await page.waitForFunction((d) => document.querySelector('#storageLocation')?.textContent === d, data);
    await page.reload();
    await page.waitForSelector('[data-model="small-music"][aria-pressed="true"]');
    assert.equal(await $('#storageLocation').textContent(), data);
    for (const width of [320, 390, 768, 1180, 1440]) {
      await page.setViewportSize({ width, height: 840 });
      assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
    }
    await $('#backStudio').click();
    await $('#taskMusic[aria-pressed="true"]').waitFor();
    assert.equal(await $('#dest').inputValue(), '舞台');
    // Two independent browser contexts can fetch all voice scripts and styles at once.
    const loadVoice = async () => {
      const extra = await browser.newPage();
      const failures = [];
      extra.on('requestfailed', (r) => {
        if (['script', 'stylesheet', 'document'].includes(r.resourceType()))
          failures.push([r.url(), r.failure().errorText]);
      });
      try {
        await extra.goto(url + 'voice', { timeout: 8000 });
        await extra.waitForFunction(
          () =>
            typeof showPerformances === 'function' &&
            typeof mountAssessment === 'function' &&
            typeof openScriptBatch === 'function',
          null,
          { timeout: 4000 }
        );
        assert.deepEqual(failures, []);
      } finally {
        await extra.close();
      }
    };
    await Promise.all([loadVoice(), loadVoice()]);
    await $('#taskVoice').click();
    await $('#newVoice:enabled').waitFor();
    assert.equal(await $('#voiceProject').inputValue(), '舞台');
    await $('#newVoice').click();
    await $('#actorName').fill('守夜人');
    await $('#actorSpeaker').selectOption('uncle_fu');
    await $('#actorStyle').fill('稳重');
    await $('#actorReadings').fill('城长=城掌');
    assert(await $('#testVoice').isDisabled());
    await $('#saveVoice').click();
    await $('#actorList [aria-pressed=true]').waitFor();
    const initialVersion = await $('#revision').inputValue();
    await $('#script').fill('城长到了。\n守住南门。');
    await page.waitForFunction(() => document.querySelector('#plan').textContent.includes('城掌到了'));
    assert(await $('#synthesize').isDisabled());
    await $('#editVoice').click();
    await $('#actorStyle').fill('克制');
    await $('#saveVoice').click();
    await page.waitForFunction(() => document.querySelector('#revision').options.length === 2);
    await $('#revision').selectOption(initialVersion);
    await $('#narrationMode').click();
    await $('#script').fill('第一幕。\n城长到了。');
    await $('#roleMode').click();
    assert.equal(await $('#script').inputValue(), '城长到了。\n守住南门。');
    await $('#narrationMode').click();
    assert.equal(await $('#script').inputValue(), '第一幕。\n城长到了。');
    await $('#roleMode').click();
    await $('#newVoice').click();
    await $('#actorName').fill('引路人');
    await $('#saveVoice').click();
    await page.waitForFunction(() =>
      document.querySelector('#actorList [aria-pressed=true]')?.innerText.includes('引路人')
    );
    assert.equal(await $('#script').inputValue(), '');
    await $('#script').fill('重兵突围，重整队伍。');
    await $('#readingBox summary').click();
    await $('[data-hint="重#1"]').selectOption('zhong4');
    await $('[data-hint="重#2"]').selectOption('chong2');
    await page.waitForFunction(() =>
      document.querySelector('#plan').textContent.includes('众兵突围，虫整队伍。')
    );
    assert.equal(await $('#script').inputValue(), '重兵突围，重整队伍。');
    assert.equal(await $('#pronunciation').inputValue(), '重#1=zhong4;重#2=chong2');
    await $('#pronunciation').fill('重=zhong4');
    assert.equal(await $('[data-hint="重#2"]').inputValue(), 'zhong4');
    await $('[data-hint="重#2"]').selectOption('chong2');
    assert.equal(await $('#pronunciation').inputValue(), '重#1=zhong4;重#2=chong2');
    await $('#pronunciation').fill('重#3=chong2');
    await $('#scriptIssue').waitFor();
    assert(await $('#synthesize').isDisabled());
    await $('#clearReadings').click();
    await $('#script').fill('左边是船坞。');
    await $('#pronunciation').fill('船坞=船五');
    await page.waitForFunction(() => document.querySelector('#plan').textContent.includes('左边是船五。'));
    await $('#actorList button').filter({ hasText: '守夜人' }).click();
    assert.equal(await $('#script').inputValue(), '城长到了。\n守住南门。');
    assert.equal(await $('#revision').inputValue(), initialVersion);
    assert.equal(await $('#pronunciation').inputValue(), '');
    await $('#actorList button').filter({ hasText: '引路人' }).click();
    assert.equal(await $('#script').inputValue(), '左边是船坞。');
    assert.equal(await $('#pronunciation').inputValue(), '船坞=船五');
    assert.equal(await $('#openRehearsal').isVisible(), false);
    for (const width of [320, 390, 768, 1180, 1440]) {
      await page.setViewportSize({ width, height: 840 });
      assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), 'voice ' + width);
    }
    await $('#designVoice').click();
    assert(await $('#useReference[aria-pressed=true]').isVisible());
    assert(await $('#recordReference').isDisabled());
    assert(await $('#saveVoice').isDisabled());
    await $('#fromLibrary').click();
    assert(await $('#referenceRights').isVisible());
    assert(await $('#recordReference').isDisabled());
    await $('#usePreset').click();
    assert(await $('#actorSpeaker').isVisible());
    await $('#close').click();
    await $('#batchOpen').click();
    await $('#batchScript').fill(
      '编号,角色,台词\nintro,守夜人,城长到了。\nintro,引路人,请进。\nend,远客,告辞。'
    );
    await $('#batchPlan').click();
    await page.waitForFunction(() => document.querySelector('#batchCheck').innerText.includes('重复编号'));
    assert.match(await $('#batchCheck').innerText(), /找不到该角色/);
    assert(await $('#batchStart').isDisabled());
    await $('#batchScript').fill('编号\t角色\t版本\t台词\t读音\nintro\t守夜人\t1\t城长到了。\t长=chang2');
    await $('#batchPlan').click();
    await $('#batchCheck .batchRow').waitFor();
    assert.match(await $('#batchCheck').innerText(), /守夜人.*v1/);
    assert.match(await $('#batchCheck').innerText(), /城常到了/);
    assert(await $('#batchStart').isDisabled());
    for (const width of [320, 390, 768, 1440]) {
      await page.setViewportSize({ width, height: 840 });
      assert(
        await $('#modal').evaluate((node) => node.scrollWidth <= node.clientWidth + 1),
        'voice batch ' + width
      );
    }
    await $('#batchHistory').click();
    await $('#batchEmpty').waitFor();
    await $('#close').click();
    await $('#voiceModel').click();
    await page.waitForSelector('[data-model="qwen3-tts-customvoice"][aria-pressed=true]');
    assert.match(await $('#modelDetails').textContent(), /中文角色配音/);
    assert.doesNotMatch(await $('#modelDetails').textContent(), /Stability|Gemma/);
    for (const slug of ['voicedesign', 'base']) {
      await $('[data-model="qwen3-tts-' + slug + '"]').click();
      await $('[data-model="qwen3-tts-' + slug + '"][aria-pressed=true]').waitFor();
      assert.doesNotMatch(await $('#modelDetails').textContent(), /Stability|Gemma/);
      assert(await $('#modelDetails [data-action="voice"]').isVisible());
      for (const width of [1051, 1180, 1366, 1440]) {
        await page.setViewportSize({ width, height: 840 });
        const clear = await page.evaluate(() => {
          const art = document.querySelector('.modelArt').getBoundingClientRect();
          return [...document.querySelectorAll('.modelLead > *, .modelIntro > p, .specs span')].every(
            (el) => {
              const box = el.getBoundingClientRect();
              return !art.width || box.top >= art.bottom || box.right <= art.left;
            }
          );
        });
        assert(clear, slug + ' intro overlaps the decorative waveform at ' + width);
      }
    }
    await $('#backStudio').click();
    await $('#newVoice:enabled').waitFor();
    assert.equal(await $('#voiceProject').inputValue(), '舞台');
    await $('#voiceProject').selectOption('');
    await page.waitForFunction(() => !document.querySelector('#actorList [aria-pressed=true]'));
    assert.equal(await $('#script').inputValue(), '');
    // Start a second workspace with two immutable local tone takes. No models or network.
    await page.goto('about:blank');
    run('./service', 'stop');
    env.SOUNDBENCH_HOME = path.join(root, 'director');
    const fixture = JSON.parse(run(python, '-B', '-m', 'tests.prepare_director', env.SOUNDBENCH_HOME));
    run('./service', 'start');
    await page.goto(url + 'voice?item=' + fixture.item);
    await $('#performanceListen summary').waitFor();
    await $('#blindTake').click();
    await $('.blindClip').first().waitFor();
    const recordingBlocked = await page.evaluate(() => {
      const event = new KeyboardEvent('keydown', {
        key: 'Enter',
        ctrlKey: true,
        cancelable: true,
        bubbles: true,
      });
      document.dispatchEvent(event);
      return !event.defaultPrevented;
    });
    assert(recordingBlocked, 'record shortcut leaked through the listening dialog');
    await $('#blindClose').click();
    assert.equal(await $('#protection option').count(), 6);
    await $('#protection').selectOption('identity');
    await $('#contrast').selectOption('steady');
    assert.equal(await $('#autoMode').inputValue(), 'smart');
    assert(await $('#copies').isDisabled());
    await $('#contrast').selectOption('');
    await $('#autoMode').selectOption('manual');
    await $('#directToggle').click();
    assert.equal(await $('.beatCard').count(), 2);
    await $('[data-beat-lead]').first().selectOption('');
    assert(await $('[data-beat-mode]').first().isDisabled());
    await $('[data-beat-pause]').fill('120');
    await $('[data-beat-stress]').last().fill('迎敌');
    await $('[data-beat-contrast]').last().selectOption('steady');
    assert.equal(await $('#autoMode').inputValue(), 'smart');
    await page.waitForFunction(() =>
      document.querySelector('#spokenPreview').textContent.includes('随我，迎敌！')
    );
    assert.equal(await $('#script').inputValue(), '守住重镇！随我迎敌！');
    assert(await $('#copies').isDisabled());
    assert.equal(await $('#copies').inputValue(), '2');
    await $('#directions summary').click();
    await $('#presetName').fill('转军令');
    await $('#saveDirection').click();
    await page.waitForFunction(() => document.querySelector('#presetList').options.length === 2);
    await $('[data-beat-pause]').fill('15');
    await $('[data-beat-contrast]').last().selectOption('forward');
    await $('#applyDirection').click();
    assert.equal(await $('[data-beat-pause]').inputValue(), '120');
    assert.equal(await $('[data-beat-contrast]').last().inputValue(), 'steady');
    assert.equal(await $('[data-beat-lead]').last().inputValue(), fixture.guide);
    for (const width of [320, 390, 768, 1366]) {
      await page.setViewportSize({ width, height: 850 });
      assert(
        await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth),
        'director ' + width
      );
    }
    await $('#directToggle').click();
    await $('#performance').selectOption('');
    await $('#directToggle').click();
    assert.equal(await $('[data-beat-mode]').first().inputValue(), 'natural');
    assert(await $('#autoMode').isDisabled());
    await $('#batchOpen').click();
    await $('#batchHistory').click();
    await $('#batchSelect').selectOption(fixture.batch);
    await $('[data-blind-line="signal"]').click();
    const blind = $('#blindBody');
    await $('.blindClip').first().waitFor();
    assert.equal(await $('.blindClip').count(), 2);
    assert.doesNotMatch(await blind.innerText(), /种子|自然表演|接近原声/);
    await $('#blindReference').click();
    await $('[data-listen]').first().click();
    const ratings = $('[data-rating]');
    assert.equal(await ratings.count(), 8);
    assert.match(await blind.innerText(), /爆发力/);
    assert.match(await blind.innerText(), /情绪到位/);
    for (let i = 0; i < 8; i++) await ratings.nth(i).selectOption(i < 4 ? '5' : '3');
    await $('#blindReveal').click();
    assert.match(await blind.innerText(), /爆发力 5/);
    assert.doesNotMatch(await blind.innerText(), /总分|本轮最高/);
    await $('#reshuffle').click();
    assert.equal(await ratings.first().inputValue(), '');
    assert.doesNotMatch(await blind.innerText(), /种子|本轮最高/);
    await $('#blindReveal').click();
    assert.doesNotMatch(await blind.innerText(), /本轮最高/);
    await $('.blindAnswer button').first().click();
    assert.equal(await $('[data-pick][aria-pressed=true]').count(), 1);
    await $('#batchExport').click();
    await $('#deliveryResult button').first().waitFor();
    await $('#batchSelect').selectOption(fixture.staged);
    await $('[data-choose-edit="anchor"]').selectOption(fixture.edited);
    assert.equal(await $('[data-pick][aria-pressed=true]').count(), 0);
    await $('[data-edit-play]').click();
    await $('#batchExport').click();
    await $('#deliveryResult button').first().waitFor();
    await $('#batchSync').click();
    await page.waitForFunction(
      (id) => document.querySelector('[data-choose-edit]')?.value === id,
      fixture.edited
    );
    await $('[data-edit-view]').click();
    await $('#restoreTake').waitFor();
    await page.goto(url + 'voice?item=' + fixture.base);
    await $('#editTake').click();
    const editor = $('#editDialog');
    await $('[data-source]').last().selectOption(fixture.alternate);
    await page.waitForFunction(
      (id) => document.querySelectorAll('[data-segment]')[1]?.dataset.loaded === id,
      fixture.alternate
    );
    assert.equal(await editor.locator('svg.quietWave').count(), 2);
    await editor.locator('[data-cut]').last().fill('80');
    assert.match(await editor.locator('[data-cut]').last().locator('..').innerText(), /保留 320 ms/);
    await editor.locator('[data-undo]').last().click();
    assert.equal(await editor.locator('[data-cut]').last().inputValue(), '0');
    await editor.locator('[data-cut]').last().fill('80');
    await editor.locator('[data-gap]').fill('60');
    await $('#previewComp').click();
    await page.waitForFunction(() => document.getElementById('compAudio').currentSrc.startsWith('blob:'));
    await $('#saveComp').click();
    await $('#restoreTake').waitFor();
    await $('#blindTake').click();
    await $('.blindClip').first().waitFor();
    assert.equal(await $('[data-tail]').count(), 2);
    await $('[data-tail]').first().click();
    assert.doesNotMatch(await blind.innerText(), /种子|对照档|重录|组合版/);
    await $('#blindReveal').click();
    assert.match(await blind.innerText(), /组合版/);
    await $('#blindClose').click();
    await $('#mixTake').click();
    await $('#mixSearch').fill('潮汐伴奏');
    await $('[data-add-layer="' + fixture.song + '"]').click();
    await $('#mixDuck').fill('5');
    await $('#saveMix').click();
    await $('#mixVersions option:nth-child(2)').waitFor({ state: 'attached' });
    for (const mode of ['direct', 'dry', 'bed', 'mono', 'mix']) {
      await $('[data-mix-mode="' + mode + '"]').click();
      await page.waitForFunction((m) => document.getElementById('mixAudio').dataset.mode === m, mode);
    }
    for (const width of [320, 390, 768, 1366]) {
      await page.setViewportSize({ width, height: 820 });
      assert(
        await page.evaluate(() => {
          const d = document.getElementById('mixDialog');
          return d.scrollWidth <= d.clientWidth + 1;
        }),
        'mix overflow ' + width
      );
    }
    await $('#closeMix').click();
    await $('#mixTake').click();
    await $('#mixVersions option:nth-child(2)').waitFor({ state: 'attached' });
    assert.equal(await $('#mixDuck').inputValue(), '5');
    await $('#mixVersions').selectOption('');
    assert.equal(await $('#mixLayers .layerCard').count(), 0);
    await $('#mixBeds').selectOption({ index: 1 });
    await $('#saveMix:enabled').waitFor();
    assert.equal(await $('#mixDuck').inputValue(), '5');
    assert.equal(await $('#mixLayers .layerCard').count(), 1);
    await $('#closeMix').click();
    await $('#restoreTake').click();
    await page.waitForFunction(() => !document.getElementById('restoreTake'));
    await page.goto(url);
    await $('#agentAccess').click();
    await $('#newKey:enabled').waitFor();
    await $('#newKey').click();
    await $('#keyLabel').fill('书房 <录音机>');
    await $('#keyScope').selectOption('studio');
    await $('#createKey').click();
    await $('#secret').waitFor();
    assert(await $('#secret').evaluate((node) => /^sb_[a-f0-9]{20}_[a-zA-Z0-9_-]{43}$/.test(node.value)));
    await $('#close').click();
    await $('#secret').waitFor({ state: 'detached' });
    await $('[data-revoke]').first().waitFor();
    assert.match(await $('#deviceList').innerText(), /书房 <录音机>/);
    assert(
      await page.evaluate(
        () =>
          ![JSON.stringify(localStorage), JSON.stringify(sessionStorage), document.body.textContent].some(
            (t) => /sb_[a-f0-9]{20}_/.test(t)
          )
      )
    );
    await $('[data-rename]').first().click();
    await $('#newLabel').fill('剪辑室 <Mac>');
    await $('#saveLabel').click();
    await page.getByText('剪辑室 <Mac>', { exact: true }).waitFor();
    await $('[data-state]').first().click();
    await $('#togglePause').click();
    await page.getByText('已暂停', { exact: true }).waitFor();
    await $('[data-state]').first().click();
    await $('#togglePause').click();
    await page.getByText('已授权', { exact: true }).waitFor();
    for (const width of [320, 390, 768, 1130, 1440]) {
      await page.setViewportSize({ width, height: 860 });
      assert(
        await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth),
        'agents ' + width
      );
    }
    await $('[data-revoke]').first().click();
    await $('#confirmRevoke').click();
    await $('[data-revoke]').first().waitFor({ state: 'detached' });
    await $('#agentHelp').click();
    await $('#body code').first().waitFor();
    await $('#close').click();
    assert(requests.every((u) => u.startsWith(url) || u.startsWith('blob:') || u.startsWith('data:')));
    assert.deepEqual(errors, []);
    console.log(
      'Browser tests passed. Independent projects, search, lineage, events, A/B, mix versions, video notes, packages, music cues, offline picker, model plans, offline validation, voice versions, reference settings, dialogue batches and script planning, storage, WAV import, paired presets, blind ratings, edited batch selection, pause preview, five mix modes, mix history, export and mobile layout.'
    );
  } catch (e) {
    console.error('Browser fixture for diagnosis', root);
    throw e;
  } finally {
    if (browser) await browser.close();
    run('./service', 'stop');
  }
  fs.rmSync(root, { recursive: true });
}
test().catch((e) => {
  console.error(e);
  process.exitCode = 1;
});
