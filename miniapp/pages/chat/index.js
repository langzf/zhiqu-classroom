const { request } = require('../../utils/request');
const { memoryRequest } = require('../../utils/memory');
const { requireAuth } = require('../../utils/auth');
const { formatDateTime, sceneLabel } = require('../../utils/format');

Page({
  data: {
    loading: true,
    creating: false,
    subjects: [],
    methods: [],
    methodIndex: 0,
    grades: [],
    gradeIndex: 0,
    selectedSubject: 0,
    conversations: []
  },

  onShow() {
    if (!requireAuth()) return;
    this.loadConversations();
    this.setData({ subjects: [], selectedSubject: 0, methods: [], methodIndex: 0, grades: [], gradeIndex: 0 });
    const ticket = this.subjectTicket = (this.subjectTicket || 0) + 1;
    request({ url: '/app/tutor/skills' }).then(options => {
      if (ticket !== this.subjectTicket || !Array.isArray(options) || !options.length) return;
      this.setData({ methods: [{ title: '自动匹配', grades: [] }, ...options] });
    }).catch(() => {});
    memoryRequest('GET', '/subjects').then(names => {
      if (ticket !== this.subjectTicket || !names || !Object.keys(names).length) return;
      const subjects = [{ id: '', label: '自由问答' }].concat(
        Object.keys(names).map(id => ({ id, label: names[id] }))
      );
      this.setData({ subjects });
    }).catch(() => {});
  },

  selectSubject(event) {
    this.setData({ selectedSubject: Number(event.detail.value) });
  },

  selectMethod(event) {
    const methodIndex = Number(event.detail.value);
    const skill = this.data.methods[methodIndex];
    const grades = skill.grades.length ? ['选择年级', ...skill.grades.map(g => g + ' 年级')] : [];
    this.setData({ methodIndex, grades, gradeIndex: 0 });
  },

  selectGrade(event) {
    this.setData({ gradeIndex: Number(event.detail.value) });
  },

  onPullDownRefresh() {
    this.loadConversations().finally(() => wx.stopPullDownRefresh());
  },

  async loadConversations() {
    this.setData({ loading: true });
    try {
      const data = await request({
        url: '/app/tutor/conversations',
        data: { page: 1, page_size: 30 }
      });
      const conversations = (data.items || []).map((item) => ({
        ...item,
        sceneLabel: sceneLabel(item.scene),
        timeText: formatDateTime(item.last_message_at || item.updated_at || item.created_at)
      }));
      this.setData({ conversations });
    } catch (err) {
      wx.showToast({ title: err.message || '加载失败', icon: 'none' });
    } finally {
      this.setData({ loading: false });
    }
  },

  async createConversation() {
    if (this.data.creating || (this.data.grades.length && !this.data.gradeIndex)) return;
    const subject = this.data.subjects[this.data.selectedSubject];
    const method = this.data.methods[this.data.methodIndex];
    const context = {};
    if (subject && subject.id) context.subject = subject.id;
    if (method && method.id) {
      context.teaching_skill = method.id;
      if (method.subject) context.subject = method.subject;
      if (method.grades.length) context.student_grade = method.grades[this.data.gradeIndex - 1];
    }
    const label = method && method.id ? method.title : subject && subject.id && subject.label;
    this.setData({ creating: true });
    try {
      const conv = await request({
        url: '/app/tutor/conversations',
        method: 'POST',
        data: {
          scene: 'free_chat',
          title: (label ? label + ' · ' : '') + `新对话 ${new Date().toLocaleString()}`,
          context: Object.keys(context).length ? context : undefined
        }
      });
      wx.navigateTo({ url: `/pages/conversation/detail?id=${conv.id}` });
    } catch (err) {
      wx.showToast({ title: err.message || '创建失败', icon: 'none' });
    } finally {
      this.setData({ creating: false });
    }
  },

  openConversation(event) {
    wx.navigateTo({ url: `/pages/conversation/detail?id=${event.currentTarget.dataset.id}` });
  }
});
