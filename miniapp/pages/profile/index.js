const { request } = require('../../utils/request');
const { memoryRequest, memoryView } = require('../../utils/memory');
const { getUser, saveUser, clearAuth, requireAuth } = require('../../utils/auth');

Page({
  data: {
    user: {},
    memory: null,
    memoryBusy: false,
    memoryRows: [],
    subjects: [],
    avatarText: '知',
    profiles: [],
    profileNames: ['默认音色'],
    selectedIndex: 0,
    selectedName: '默认音色',
    voiceProfileId: null,
    autoPlay: false
  },

  onShow() {
    if (!requireAuth()) return;
    const user = getUser() || {};
    this.setData({
      user,
      avatarText: (user.nickname || '知').slice(0, 1)
    });
    this.loadUser();
    this.loadVoiceData();
    this.loadMemory();
  },

  async loadMemory() {
    const owner = getUser() || {};
    const ticket = this.memoryTicket = (this.memoryTicket || 0) + 1;
    this.setData(memoryView(null));
    try {
      const state = await memoryRequest();
      if (ticket !== this.memoryTicket || owner.id !== (getUser() || {}).id) return;
      this.setData(memoryView(state, this.data.memorySubject && this.data.memorySubject.id));
    } catch {
      // A missing pilot or an old server must not block the rest of the profile.
    }
  },

  selectMemorySubject(event) {
    const subject = this.data.subjects[Number(event.detail.value)];
    this.setData(memoryView(this.data.memory, subject.id));
  },

  async changeMemory(title, content, method, suffix, data) {
    if (this.data.memoryBusy) return;
    const ticket = this.memoryTicket;
    const current = this.data.memory;
    this.setData({ memoryBusy: true });
    try {
      const result = await wx.showModal({ title, content, confirmText: '确认' });
      if (!result.confirm || ticket !== this.memoryTicket) return;
      const state = await memoryRequest(method, suffix, data);
      if (ticket !== this.memoryTicket) return;
      this.setData(memoryView(state, this.data.memorySubject.id));
      wx.showToast({ title: '已更新', icon: 'success' });
    } catch {
      wx.showToast({ title: '未保存，请刷新后重试', icon: 'none' });
      await this.loadMemory();
    } finally {
      this.setData({ memoryBusy: false });
      if (ticket === this.memoryTicket && this.data.memory === current) {
        this.setData({ 'memory.enabled': current.enabled });
      }
    }
  },

  toggleMemory(event) {
    const enabled = !!event.detail.value;
    this.setData({ 'memory.enabled': !enabled });
    return this.changeMemory(enabled ? '开启学习记忆' : '关闭学习记忆',
      enabled ? '允许助教在同一账号、同一学科的对话中使用你确认的偏好？讲解偏好保留90天，近期目标保留30天。'
        : '暂停使用并停止新增。已保存的偏好保留至到期，也可以单独清空。',
      'PUT', '/settings', { enabled, epoch: this.data.memory.epoch });
  },

  selectPreference(event) {
    const row = this.data.memoryRows[event.currentTarget.dataset.index];
    const index = Number(event.detail.value);
    const subject = this.data.memorySubject;
    const data = { epoch: this.data.memory.epoch, subject: subject.id, key: row.key, value: row.values[index] };
    if (row.item) data.version = row.item.version;
    return this.changeMemory('确认学习偏好', '记住' + subject.name + '偏好「' + row.names[index] + '」' + row.days + '天？',
      row.item ? 'PUT' : 'POST', row.item ? '/' + row.item.id : '', data);
  },

  forgetMemory(event) {
    const id = event.currentTarget.dataset.id;
    return this.changeMemory(id ? '忘记这条偏好？' : '清空所有学科的学习记忆？',
      '聊天记录不会被删除。', 'DELETE', (id ? '/' + id : '') + '?epoch=' + this.data.memory.epoch);
  },

  async loadUser() {
    try {
      const user = await request({ url: '/app/user/me' });
      saveUser(user);
      this.setData({
        user,
        avatarText: (user.nickname || '知').slice(0, 1)
      });
    } catch (err) {
      // Keep cached user info.
    }
  },

  async loadVoiceData() {
    try {
      const [profiles, setting] = await Promise.all([
        request({ url: '/app/voice/profiles' }),
        request({ url: '/app/voice/settings' })
      ]);
      const names = ['默认音色'].concat((profiles || []).map((item) => item.name));
      const profileId = setting.voice_profile_id || null;
      const selectedIndex = profileId ? Math.max(0, (profiles || []).findIndex((item) => item.id === profileId) + 1) : 0;
      this.setData({
        profiles: profiles || [],
        profileNames: names,
        selectedIndex,
        selectedName: names[selectedIndex] || '默认音色',
        voiceProfileId: profileId,
        autoPlay: !!setting.auto_play
      });
    } catch (err) {
      wx.showToast({ title: err.message || '语音设置加载失败', icon: 'none' });
    }
  },

  async onVoiceChange(event) {
    const index = Number(event.detail.value || 0);
    const profile = index > 0 ? this.data.profiles[index - 1] : null;
    await this.saveSetting(profile ? profile.id : null, this.data.autoPlay);
  },

  async onAutoPlayChange(event) {
    await this.saveSetting(this.data.voiceProfileId, !!event.detail.value);
  },

  async saveSetting(voiceProfileId, autoPlay) {
    try {
      const setting = await request({
        url: '/app/voice/settings',
        method: 'PATCH',
        data: {
          voice_profile_id: voiceProfileId,
          auto_play: autoPlay
        }
      });
      const selectedIndex = setting.voice_profile_id
        ? Math.max(0, this.data.profiles.findIndex((item) => item.id === setting.voice_profile_id) + 1)
        : 0;
      this.setData({
        selectedIndex,
        selectedName: this.data.profileNames[selectedIndex] || '默认音色',
        voiceProfileId: setting.voice_profile_id || null,
        autoPlay: !!setting.auto_play
      });
    } catch (err) {
      wx.showToast({ title: err.message || '保存失败', icon: 'none' });
    }
  },

  logout() {
    this.memoryTicket += 1;
    this.setData(memoryView(null));
    clearAuth();
    wx.redirectTo({ url: '/pages/login/index' });
  }
});
