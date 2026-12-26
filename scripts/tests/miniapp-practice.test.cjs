const test = require('node:test');
const assert = require('node:assert/strict');
let page;
let token = 'student';
const requests = [];
const question = { id: 'sample', title: '数学', question: '1+1', options: ['1', '2'] };
const graded = { ...question, selected_index: 0, correct_index: 1, explanation: '1+1=2' };
const event = { currentTarget: { dataset: { index: 0 } }, detail: { value: '0' } };
global.Page = def => {
  page = def;
  page.setData = changes => {
    for (const [key, value] of Object.entries(changes)) {
      if (key === 'items[0]') page.data.items[0] = value;
      else if (key === 'items[0].selected') page.data.items[0].selected = value;
      else page.data[key] = value;
    }
  };
};
global.wx = {
  getStorageSync: () => token,
  request(req) {
    if (!req.url.includes('/app/learning/choices')) return;
    requests.push(req);
    if (req.method === 'GET') respond(req, { total: 1, page_size: 10, items: [question] });
  }
};
function respond(req, data) {
  req.success({ statusCode: 200, data: { code: 0, data } });
}
require('../../miniapp/pages/practice/index');

test('submit only selected index, disallow double taps and retain server grading', async () => {
  await page.load(1);
  assert.equal(page.data.items[0].graded, false);
  await page.submit(event);
  assert.equal(requests.length, 1);
  page.pick(event);
  const first = page.submit(event);
  await page.submit(event);
  assert.equal(requests.length, 2);
  assert.deepEqual(requests[1].data, { selected_index: 0 });
  respond(requests[1], graded);
  await first;
  assert.equal(page.data.items[0].result, '正确答案：B');
  await page.submit(event);
  assert.equal(requests.length, 2);
});

test('late results cannot overwrite another session or a hidden page', async () => {
  await page.load(1);
  page.pick(event);
  const pending = page.submit(event);
  token = 'different';
  respond(requests.at(-1), graded);
  await pending;
  assert.equal(page.data.items[0].graded, false);
  await page.load(1);
  page.pick(event);
  const stale = page.submit(event);
  page.onHide();
  respond(requests.at(-1), graded);
  await stale;
  assert.deepEqual(page.data.items, []);
});
