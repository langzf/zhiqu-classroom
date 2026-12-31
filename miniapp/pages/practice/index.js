const { request } = require('../../utils/request');
const { requireAuth, getToken } = require('../../utils/auth');

function view(row) {
  const graded = Number.isInteger(row.correct_index);
  return {
    ...row, graded, selected: graded ? row.selected_index : -1,
    result: graded && (row.correct_index === row.selected_index ? '回答正确' : '正确答案：' + 'ABCDEF'[row.correct_index]),
    options: row.options.map((option, i) => 'ABCDEF'[i] + '. ' + option)
  };
}

Page({
  data: { loading: true, items: [], page: 1, pages: 1, failed: false, busy: false },
  onLoad(options) {
    this.pointId = options.point;
  },
  onShow() {
    if (requireAuth()) this.load(1);
  },
  onHide() {
    this.ticket++;
    this.setData({ items: [], busy: false });
  },
  onUnload() {
    this.ticket++;
  },
  async load(page) {
    const ticket = this.ticket = (this.ticket || 0) + 1;
    const token = getToken();
    this.setData({ loading: true, failed: false, busy: false });
    try {
      const data = await request({ url: '/app/learning/choices', data: { page, page_size: 10, ...(this.pointId ? { point_id: this.pointId } : {}) } });
      if (ticket !== this.ticket || token !== getToken()) return;
      this.setData({ page, pages: Math.ceil(data.total / data.page_size), items: data.items.map(view), loading: false });
    } catch {
      if (ticket === this.ticket) this.setData({ loading: false, failed: true });
    }
  },
  changePage(event) {
    if (!this.data.busy) this.load(Number(event.currentTarget.dataset.page));
  },
  pick(event) {
    const { index } = event.currentTarget.dataset;
    if (this.data.busy || this.data.items[index].graded) return;
    this.setData({ ['items[' + index + '].selected']: Number(event.detail.value) });
  },
  async submit(event) {
    const { index } = event.currentTarget.dataset;
    const row = this.data.items[index];
    if (this.data.busy || !row || row.graded || row.selected < 0) return;
    const ticket = this.ticket;
    const token = getToken();
    this.setData({ busy: true });
    try {
      const updated = await request({
        url: '/app/learning/choices/' + row.id + '/submit',
        method: 'POST', data: { selected_index: row.selected }
      });
      if (ticket === this.ticket && token === getToken()) {
        this.setData({ ['items[' + index + ']']: view(updated) });
      }
    } catch {
      if (ticket === this.ticket && token === getToken()) {
        wx.showToast({ title: '提交未确认，请核对结果', icon: 'none' });
        this.load(this.data.page);
      }
    } finally {
      if (ticket === this.ticket) this.setData({ busy: false });
    }
  }
});
