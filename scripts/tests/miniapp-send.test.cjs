const test = require('node:test');
const assert = require('node:assert/strict');

let page;
const recorder = { onStop(fn) { this.finish = fn; }, onError() {}, start() {}, stop() {} };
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

test('unloaded conversation cannot submit a stale recorder callback', () => {
  sent.length = 0;
  page.toggleRecord();
  page.onUnload();
  recorder.finish({ tempFilePath: 'stale.mp3' });
  assert.equal(sent.length, 0);
});
