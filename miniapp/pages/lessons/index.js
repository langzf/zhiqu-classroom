const { request, downloadAudio } = require('../../utils/request');
const { requireAuth } = require('../../utils/auth');

Page({
  data: { items: [], busy: true, index: 0, error: '', page: 1, pages: 1 },
  onLoad(options) {
    if (!requireAuth()) return;
    this.options = options;
    this.load();
  },
  onHide() { this.stop(); this.stopDemo(); },
  onUnload() { this.closed = true; this.stop(); this.stopDemo(); },

  async load() {
    const { book, chapter, point } = this.options;
    const root = '/app/content/';
    this.setData({ busy: true, error: '' });
    try {
      let items = [], next, detail, pages = 1;
      if (point) {
        this.url = root + 'knowledge-points/' + encodeURIComponent(point) + '/lesson';
        detail = await request({ url: this.url });
      } else if (chapter) {
        items = await request({ url: root + 'chapters/' + encodeURIComponent(chapter) + '/knowledge-points' });
        next = 'point';
      } else if (book) {
        const result = await request({ url: root + 'textbooks/' + encodeURIComponent(book) });
        items = result.chapters;
        next = 'chapter';
      } else {
        const result = await request({ url: root + 'textbooks', data: { page: this.data.page, page_size: 30 } });
        items = result.items;
        pages = Math.ceil(result.total / 30);
        next = 'book';
      }
      if (this.closed) return;
      this.setData({ items, pages, next: next || '', detail: detail || null, busy: false });
      if (detail) this.showStep(0);
    } catch (err) {
      if (!this.closed) this.setData({ error: err.message || '加载失败', busy: false });
    }
  },
  turn(e) { this.setData({ page: Number(e.currentTarget.dataset.page) }); this.load(); },
  open(e) {
    wx.navigateTo({ url: '/pages/lessons/index?' + this.data.next + '=' + e.currentTarget.dataset.id });
  },
  ask(e) {
    const point = e.currentTarget.dataset.id;
    const lesson = this.data.detail && this.data.detail.lesson;
    const suffix = lesson ? '&version=' + lesson.version + '&step=' + this.data.index +
      (!this.data.step && this.data.result ? '&selected=' + this.data.selected : '') : '';
    wx.navigateTo({ url: '/pages/conversation/detail?point=' + point + suffix });
  },
  move(e) { this.showStep(Number(e.currentTarget.dataset.index)); },
  showStep(index) {
    const lesson = this.data.detail.lesson;
    if (!lesson) return;
    this.stop();
    const step = lesson.steps[index] || null;
    const row = (step || lesson.quiz).row;
    const cells = row ? Array.from({ length: row.count }, (_, i) => i + 1) : [];
    this.stopDemo();
    this.setData({ index, step, row: row || null, cells, board: step && step.board || null,
      turn: 0, game: false, done: false, hint: '', wrong: -1 });
    if (step && step.board) this.focus(0);
  },
  focus(index) {
    const card = this.data.board.cards[index];
    const dots = Array.from({ length: card.count || 0 }, (_, i) => i);
    this.setData({ focusIndex: index, card, dots, hint: '', wrong: -1 });
  },
  stopDemo() {
    clearInterval(this.timer);
    if (!this.closed && this.data.demo) this.setData({ demo: false });
  },
  demo() {
    if (this.data.demo) return this.stopDemo();
    this.setData({ game: false, demo: true, done: false, turn: 0 });
    this.focus(0);
    this.timer = setInterval(() => {
      if (this.closed || this.data.focusIndex + 1 >= this.data.board.cards.length) return this.stopDemo();
      this.focus(this.data.focusIndex + 1);
    }, 2300);
  },
  challenge() {
    this.stopDemo();
    const order = this.data.board.cards.map((_, i) => i);
    for (let i = order.length - 1; i > 0; i--) {
      const j = Math.floor(Math.random() * (i + 1));
      [order[i], order[j]] = [order[j], order[i]];
    }
    this.order = order;
    this.setData({ game: true, done: false, turn: 0 });
    this.focus(order[0]);
  },
  chooseCard(e) {
    this.stopDemo();
    const i = Number(e.currentTarget.dataset.index);
    if (!this.data.game || this.data.done) return this.focus(i);
    if (i !== this.data.focusIndex) {
      const card = this.data.board.cards[i];
      return this.setData({ wrong: i, hint: '再想想：' + card.label + ' · ' + card.caption });
    }
    const turn = this.data.turn + 1;
    this.setData({ turn, done: turn === this.order.length, wrong: -1, hint: '' });
    if (turn < this.order.length) this.focus(this.order[turn]);
  },
  async check(e) {
    if (this.data.checking) return;
    this.setData({ checking: true });
    try {
      const result = await request({ url: this.url + '/' + this.data.detail.lesson.version + '/check',
        method: 'POST', data: { selected: Number(e.currentTarget.dataset.index) } });
      if (!this.closed) this.setData({ result, selected: Number(e.currentTarget.dataset.index) });
    } catch (err) {
      wx.showToast({ icon: 'none', title: err.message || '自测失败' });
    } finally {
      if (!this.closed) this.setData({ checking: false });
    }
  },
  stop() {
    this.ticket = (this.ticket || 0) + 1;
    if (this.player) { this.player.destroy(); this.player = null; }
    if (this.file) {
      wx.getFileSystemManager().unlink({ filePath: this.file, fail() {} });
      this.file = null;
    }
    if (!this.closed) this.setData({ playing: false });
  },
  async listen() {
    if (this.data.playing) return this.stop();
    const ticket = this.ticket;
    this.setData({ playing: true });
    const fail = () => {
      if (ticket !== this.ticket) return;
      this.stop();
      wx.showToast({ icon: 'none', title: '朗读暂不可用' });
    };
    try {
      const audio = await downloadAudio(this.url + '/' + this.data.detail.lesson.version + '/audio/' + this.data.index);
      if (ticket !== this.ticket) return;
      this.file = wx.env.USER_DATA_PATH + '/lesson-' + Date.now() + '.mp3';
      wx.getFileSystemManager().writeFileSync(this.file, audio);
      this.player = wx.createInnerAudioContext();
      this.player.onError(fail);
      this.player.onEnded(() => { if (ticket === this.ticket) this.stop(); });
      this.player.src = this.file;
      this.player.play();
    } catch { fail(); }
  },
  practice() {
    wx.navigateTo({ url: '/pages/practice/index?point=' + this.data.detail.id });
  }
});
