const test = require('node:test');
const assert = require('node:assert/strict');

let page;
const recorder = {
  onStart(fn) { this.started = fn; }, onStop(fn) { this.finish = fn; },
  onError(fn) { this.fail = fn; }, start() { this.started(); }, stop() {}
};
const touch = { changedTouches: [{ identifier: 0 }] };
const sent = [];
const pair = { user_message: { id: 'question' }, assistant_message: { id: 'answer' } };
global.Page = definition => {
  page = Object.assign(definition, {
    setData(changes) { Object.assign(this.data, changes); },
    maybeAutoPlay() {}
  });
};
global.wx = {
  getRecorderManager: () => recorder,
  getStorageSync: () => '',
  showToast() {},
  authorize({ success }) { success(); },
  uploadFile(opts) {
    sent.push(opts);
    if (sent.length === 1) return opts.fail({ errMsg: 'network interrupted' });
    opts.success({ statusCode: 200, data: JSON.stringify({ code: 0, data: pair }) });
  },
  request(opts) {
    if (opts.url.endsWith('/v1/logs/batch')) return;
    sent.push(opts);
    if (sent.length === 1) return opts.fail({ errMsg: 'network interrupted' });
    opts.success({ statusCode: 200, data: { code: 0, data: pair } });
  }
};
require('../../miniapp/pages/conversation/detail.js');

test('voice stays playable on failure and manual retry reuses the upload key', async () => {
  page.data.id = 'demo';
  await page.onRecordStop({ tempFilePath: 'local.mp3' });
  const failed = page.data.messages[0];
  assert.equal(failed.failed, true);
  assert.equal(failed.metadata.audio.url, 'local.mp3');
  assert.equal(sent.length, 1);
  await page.retryVoice({ currentTarget: { dataset: { id: failed.id } } });
  assert.equal(sent.length, 2);
  assert.equal(sent[0].header['Idempotency-Key'], failed.id);
  assert.equal(sent[1].header['Idempotency-Key'], failed.id);
  assert.deepEqual(page.data.messages.map(m => m.id), ['question', 'answer']);
});

test('text retries reuse the key but a new deliberate send does not', async () => {
  sent.length = 0;
  page.data.input = '同一条消息';
  await page.send();
  assert.equal(page.data.input, '同一条消息');
  await page.send();
  page.data.input = '同一条消息';
  await page.send();
  const keys = sent.map(item => item.header['Idempotency-Key']);
  assert.ok(keys[0]);
  assert.equal(keys[0], keys[1]);
  assert.notEqual(keys[1], keys[2]);
});

test('memory suggestion waits for the current job and never confirms a stale card', async t => {
  let calls = 0;
  const shown = [];
  t.mock.method(wx, 'request', opts => {
    if (!opts.url.endsWith('/tutor/memory')) return;
    calls++;
    const data = {
      available: true, items: [], subjects: { math: '数学' },
      fields: { style: { label: '讲解方式', days: 90, options: { hint: '先给提示', example: '先举例子' } } },
      processing: calls === 1 ? ['demo'] : [],
      candidates: [{ id: 'one', conversation_id: 'demo', key: 'style', subject: 'math',
        value: calls === 1 ? 'hint' : 'example' }]
    };
    opts.success({ statusCode: 200, data: { code: 0, data } });
  });
  wx.showModal = async ({ content }) => { shown.push(content); return { confirm: false }; };
  page.data.id = 'demo';
  await page.offerPreference();
  assert.equal(calls, 2);
  assert.deepEqual(shown, ['记住「先举例子」90天？']);
  calls = 0;
  const old = page.offerPreference();
  page.suggestionTicket++;
  await old;
  assert.equal(shown.length, 1);
});

test('hold to record, release once to send and ignore a second finger', async t => {
  const stops = t.mock.method(recorder, 'stop');
  const submit = t.mock.method(page, 'submitVoice', async () => {});
  page.startRecord(touch);
  assert.equal(page.data.recording, true);
  page.endRecord({ changedTouches: [{ identifier: 1 }] });
  assert.equal(stops.mock.callCount(), 0);
  page.endRecord(touch);
  page.endRecord(touch);
  assert.equal(stops.mock.callCount(), 1);
  recorder.finish({ tempFilePath: 'ok.mp3', duration: 1200 });
  recorder.finish({ tempFilePath: 'duplicate.mp3', duration: 1200 });
  assert.equal(submit.mock.callCount(), 1);
  assert.equal(page.data.recording, false);
});

test('release before authorization or recorder start cannot send later', t => {
  let authorize;
  t.mock.method(wx, 'authorize', opts => { authorize = opts.success; });
  const starts = t.mock.method(recorder, 'start', () => {});
  const stops = t.mock.method(recorder, 'stop');
  const submit = t.mock.method(page, 'submitVoice', async () => {});
  page.startRecord(touch);
  page.endRecord(touch);
  authorize();
  assert.equal(starts.mock.callCount(), 0);
  page.startRecord(touch);
  authorize();
  page.endRecord(touch);
  recorder.started();
  assert.equal(stops.mock.callCount(), 1);
  recorder.finish({ tempFilePath: 'late.mp3', duration: 900 });
  assert.equal(submit.mock.callCount(), 0);
  assert.equal(page.data.recording, false);
});

test('cancel, background, short tap and recorder error discard the clip', t => {
  const submit = t.mock.method(page, 'submitVoice', async () => {});
  for (const action of ['cancelRecord', 'onHide', 'endRecord']) {
    page.startRecord(touch);
    page[action](touch);
    recorder.finish({ tempFilePath: 'unused.mp3', duration: action === 'endRecord' ? 30 : 850 });
    assert.equal(page.data.recording, false);
  }
  page.startRecord(touch);
  recorder.fail();
  assert.equal(page.data.recording, false);
  assert.equal(submit.mock.callCount(), 0);
});

test('unloaded conversation cannot submit a stale recorder callback', () => {
  sent.length = 0;
  page.startRecord(touch);
  page.onUnload();
  recorder.finish({ tempFilePath: 'stale.mp3' });
  assert.equal(sent.length, 0);
});

test('point lookup is read-only; first send creates a scoped conversation and follow-up drops step', async t => {
  const calls = [];
  t.mock.method(wx, 'request', opts => {
    if (opts.url.endsWith('/v1/logs/batch')) return;
    calls.push(opts);
    const data = opts.url.endsWith('/conversation') ?
      { id: opts.method === 'GET' ? null : 'topic', title: '学习序数' } : pair;
    opts.success({statusCode: 200, data: {code: 0, data}});
  });
  page = { ...page, closed: false, data: { ...page.data, recording: false, sending: false, id: '', messages: [] } };
  page.pointUrl = '/app/content/knowledge-points/example/conversation';
  page.query = '?version=lesson&step=0';
  await page.lookup();
  assert.equal(calls.length, 1);
  assert.equal(calls[0].method, 'GET');
  assert.equal(page.data.pointTitle, '学习序数');
  await page.quick({currentTarget: {dataset: {text: '举个例子'}}});
  assert.equal(calls[1].method, 'POST');
  assert.equal(calls[1].data.restart, false);
  assert.ok(calls[2].url.endsWith('/topic/messages/sync?version=lesson&step=0'));
  page.data.input = '换一个';
  await page.send();
  assert.ok(calls[3].url.endsWith('/topic/messages/sync'));
  page.restart();
  assert.equal(page.data.id, '');
  await page.onRecordStop({tempFilePath: 'point.mp3'});
  assert.equal(calls[4].data.restart, true);
  assert.notEqual(calls[1].data.request_id, calls[4].data.request_id);
});

test('lesson history opens the selected thread, not the latest, and skips preferences', async t => {
  const calls = [];
  t.mock.method(wx, 'request', opts => {
    if (opts.url.endsWith('/v1/logs/batch')) return;
    calls.push(opts.url);
    const data = opts.url.endsWith('/old') ? { id: 'old', lesson_point_id: 'p1', title: '原问题', message_count: 2 }
      : opts.url.endsWith('/messages') ? { items: [{ id: 'one' }] } : pair;
    opts.success({ statusCode: 200, data: { code: 0, data } });
  });
  page = { ...page, closed: false, historyId: 'old', pointUrl: null, query: '',
    data: { ...page.data, recording: false, sending: false, messages: [] } };
  await page.lookup();
  assert.equal(page.data.pointTitle, '原问题');
  assert.equal(page.data.messages[0].id, 'one');
  page.data.input = '以后慢点讲';
  await page.send();
  assert.equal(calls.length, 3);
  assert.ok(calls[2].endsWith('/old/messages/sync'));
  assert.ok(page.pointUrl.endsWith('/p1/conversation'));
});

test('late general response cannot replace lesson results or their pagination', async t => {
  let chat;
  const calls = [];
  t.mock.method(global, 'Page', def => { chat = { ...def, setData(data) { Object.assign(this.data, data); } }; });
  t.mock.method(wx, 'request', opts => { if (opts.url.endsWith('/conversations')) calls.push(opts); });
  require('../../miniapp/pages/chat/index.js');
  const general = chat.loadConversations();
  const lesson = chat.selectScope({ currentTarget: { dataset: { scope: 'lesson' } } });
  const reply = (n, id) => calls[n].success({ statusCode: 200, data: { code: 0,
    data: { items: [{ id }], total_pages: 2 } } });
  reply(1, 'L1');
  await lesson;
  reply(0, 'G1');
  await general;
  const more = chat.onReachBottom();
  assert.deepEqual(calls[2].data, { scope: 'lesson', page: 2, page_size: 30 });
  reply(2, 'L2');
  await more;
  assert.deepEqual(chat.data.conversations.map(item => item.id), ['L1', 'L2']);
});
