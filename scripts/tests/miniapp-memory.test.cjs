const test = require('node:test');
const assert = require('node:assert/strict');

const pages = [];
const sent = [];
let confirm = false;
let state;
global.Page = def => pages.push(Object.assign(def, {
  setData(changes) {
    for (const [key, value] of Object.entries(changes)) {
      if (key === 'memory.enabled') this.data.memory.enabled = value;
      else this.data[key] = value;
    }
  }
}));
global.wx = {
  getStorageSync: () => 'test',
  showToast() {},
  navigateTo() {},
  showModal: async () => ({ confirm }),
  request(req) {
    if (!req.url.includes('/app/tutor/')) return;
    sent.push(req);
    let data = state;
    if (req.url.endsWith('/skills')) data = state.skills || [];
    if (req.url.endsWith('/subjects')) data = state.enabled ? state.subjects : {};
    if (req.url.endsWith('/conversations')) data = { id: 'test', items: [] };
    req.success({ statusCode: 200, data: { code: 0, data } });
  }
};
require('../../miniapp/pages/profile/index');
require('../../miniapp/pages/chat/index');
const [profile, chat] = pages;
const change = value => ({ detail: { value }, currentTarget: { dataset: { index: 0 } } });

test('preferences require confirmation and corrections use the current subject, version and epoch', async () => {
  state = { available: true, enabled: false, epoch: 0, items: [],
    subjects: { math: '数学', english: '英语' },
    fields: { style: { label: '讲解方式', days: 90, options: { hint: '先给提示', steps: '分步讲解' } } } };
  await profile.loadMemory();
  await profile.toggleMemory(change(true));
  assert.equal(sent.length, 1);
  assert.equal(profile.data.memory.enabled, false);
  confirm = true;
  state = { ...state, enabled: true, epoch: 1 };
  await profile.toggleMemory(change(true));
  assert.equal(sent.at(-1).method, 'PUT');
  assert.deepEqual(sent.at(-1).data, { enabled: true, epoch: 0 });
  const pref = { subject: 'math', key: 'style', value: 'hint' };
  state = { ...state, epoch: 2, items: [{ ...pref, id: 'a', version: 1, expires_at: '2027-06-01T00:00:00Z' }] };
  await profile.selectPreference(change(0));
  assert.equal(sent.at(-1).method, 'POST');
  assert.deepEqual(sent.at(-1).data, { ...pref, epoch: 1 });
  assert.equal(profile.data.memoryRows[0].valueLabel, '先给提示');
  profile.selectMemorySubject(change(1));
  assert.equal(profile.data.memoryRows[0].item, null);
  profile.selectMemorySubject(change(0));
  await profile.selectPreference(change(1));
  assert.equal(sent.at(-1).method, 'PUT');
  assert.deepEqual(sent.at(-1).data, { ...pref, value: 'steps', epoch: 2, version: 1 });
  state = { ...state, epoch: 4, enabled: false };
  await profile.loadMemory();
  assert.equal(profile.data.memoryRows.length, 1);
  await profile.forgetMemory({ currentTarget: { dataset: { id: 'a' } } });
  assert.equal(sent.at(-1).method, 'DELETE');
  assert.ok(sent.at(-1).url.endsWith('/memory/a?epoch=4'));
});

test('a proposed replacement displays the old value and sends only the decision and epoch', async () => {
  state = {
    available: true, enabled: true, suggestions: true, extract_available: true, epoch: 5,
    subjects: { math: '数学' },
    fields: { style: { label: '讲解方式', days: 90, options: { hint: '先给提示', steps: '分步讲解' } } },
    items: [{ id: 'old', key: 'style', value: 'hint', subject: 'math' }],
    candidates: [{ id: 'new', key: 'style', value: 'steps', subject: 'math', conversation_id: 'conv' }]
  };
  confirm = true;
  await profile.loadMemory();
  const item = profile.data.proposals[0];
  assert.equal(item.conversationId, 'conv');
  assert.match(item.text, /分步讲解.*替换.*先给提示/);
  await profile.decide({ currentTarget: { dataset: { index: 0, action: 'accept' } } });
  assert.deepEqual(sent.at(-1).data, { epoch: 5, accept: true });
  assert.ok(sent.at(-1).url.endsWith('/memory/candidates/new'));
  await profile.decide({ currentTarget: { dataset: { index: 0 } } });
  assert.deepEqual(sent.at(-1).data, { epoch: 5, accept: false });
});

test('chat fetches subject names and sends no preferences or owner ID', async () => {
  state = { enabled: true, subjects: { math: '数学' } };
  chat.onShow();
  await new Promise(resolve => setImmediate(resolve));
  assert.ok(sent.at(-1).url.endsWith('/memory/subjects'));
  await chat.createConversation();
  assert.equal(sent.at(-1).data.context, undefined);
  chat.selectSubject(change(1));
  await chat.createConversation();
  assert.deepEqual(sent.at(-1).data.context, { subject: 'math' });
  state.enabled = false;
  chat.onShow();
  await new Promise(resolve => setImmediate(resolve));
  assert.deepEqual(chat.data.subjects, []);
});

test('teaching selection works without memory and clears grade on reset', async () => {
  state = { enabled: false, skills: [{ id: 'guided_math', title: '数学引导', subject: 'math', grades: [3, 4] }] };
  chat.onShow();
  await new Promise(resolve => setImmediate(resolve));
  chat.selectMethod(change(1));
  const before = sent.length;
  await chat.createConversation();
  assert.equal(sent.length, before);
  chat.selectGrade(change(2));
  await chat.createConversation();
  assert.deepEqual(sent.at(-1).data.context, { subject: 'math', student_grade: 4, teaching_skill: 'guided_math' });
  chat.selectMethod(change(0));
  await chat.createConversation();
  assert.equal(sent.at(-1).data.context, undefined);
});
