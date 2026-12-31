const test = require('node:test');
const assert = require('node:assert/strict');

const calls = [], routes = [];
let page;
global.Page = def => {
  page = { ...def, setData(items) { Object.assign(this.data, items); } };
};
global.wx = {
  getStorageSync: () => 'test',
  navigateTo: ({ url }) => routes.push(url),
  request(opts) {
    if (opts.url.endsWith('/v1/logs/batch')) return;
    calls.push(opts);
    const data = opts.url.endsWith('/check') ? { correct: false, feedback: '注意方向' } : {
      id: 'point1', title: '序数', choices: 1, lesson: {
        version: 'version1', steps: [{ title: '第一步' }, { title: '第二步' }],
        quiz: { row: { count: 5, marked: 2, direction: 'right' } }
      }
    };
    opts.success({ statusCode: 200, data: { code: 0, data } });
  }
};
require('../../miniapp/pages/lessons/index.js');

test('point and self-test links carry only scoped IDs and the chosen index', async () => {
  const point = { currentTarget: { dataset: { id: 'point1' } } };
  page.ask(point);
  assert.equal(routes.pop(), '/pages/conversation/detail?point=point1');
  page.options = { point: 'point1' };
  await page.load();
  assert.equal(calls.length, 1);
  page.showStep(1);
  page.ask(point);
  assert.equal(routes.pop(), '/pages/conversation/detail?point=point1&version=version1&step=1');
  page.showStep(2);
  assert.equal(page.data.cells.length, 5);
  await page.check({ currentTarget: { dataset: { index: 0 } } });
  assert.deepEqual(calls.at(-1).data, { selected: 0 });
  assert.equal(page.data.result.feedback, '注意方向');
  page.ask(point);
  assert.equal(routes.pop(), '/pages/conversation/detail?point=point1&version=version1&step=2&selected=0');
  page.practice();
  assert.equal(routes.pop(), '/pages/practice/index?point=point1');
});

test('role swap, lesson game feedback, replay and timer cleanup', () => {
  const lesson = require('../../services/examples/first_reading.json')[1].lesson;
  page.data.detail = { lesson };
  page.showStep(0);
  assert.equal(page.data.card.anchor, 'left');
  page.demo();
  page.showStep(1);
  assert.equal(page.data.demo, false);
  assert.equal(page.data.card.anchor, 'center');
  page.challenge();
  const pick = index => page.chooseCard({ currentTarget: { dataset: { index } } });
  pick((page.data.focusIndex + 1) % 3);
  assert.match(page.data.hint, /再想想/);
  for (let i = 0; i < 3; i++) pick(page.data.focusIndex);
  assert.equal(page.data.done, true);
  page.challenge();
  assert.equal(page.data.turn, 0);
  page.showStep(3);
  assert.equal(page.data.board, null);
});
