const {
  downloadAudio,
  request,
  requestAudio,
  sendMessage,
  sendVoiceMessage
} = require('../../utils/request');
const { requireAuth } = require('../../utils/auth');
const { memoryRequest, proposals } = require('../../utils/memory');
const { createTraceContext, reportTraceLog } = require('../../utils/trace');

const recorder = wx.getRecorderManager();
// RecorderManager is shared by pages. Keep ownership until its final callback.
let active = null;
recorder.onStart(() => {
  if (!active) return;
  active.started = true;
  if (active.released) recorder.stop();
  else active.page.setData({ recordHint: '正在录音，松开发送' });
});
recorder.onStop((res) => {
  const session = active;
  active = null;
  if (!session || session.page.closed) return;
  const page = session.page;
  page.setData({ recording: false });
  if (session.cancelled) return;
  if (!res.tempFilePath || res.duration < 500 || res.fileSize === 0) {
    wx.showToast({ title: '请按住话筒说话', icon: 'none' });
    return;
  }
  page.onRecordStop(res);
});
recorder.onError(() => {
  const session = active;
  active = null;
  if (!session || session.page.closed) return;
  session.page.setData({ recording: false });
  if (!session.cancelled) wx.showToast({ title: '录音失败', icon: 'none' });
});
let audioContext = null;

Page({
  data: {
    id: '',
    messages: [],
    input: '',
    sending: false,
    recording: false,
    voiceProfileId: null,
    autoPlay: false,
    playingMessageId: '',
    audioLoadingMessageId: '',
    scrollIntoView: ''
  },

  onLoad(options) {
    if (!requireAuth()) return;
    this.query = '';
    if (options.point) {
      this.pointUrl = '/app/content/knowledge-points/' + encodeURIComponent(options.point) + '/conversation';
      this.query = options.version && options.step !== undefined
        ? '?version=' + encodeURIComponent(options.version) + '&step=' + encodeURIComponent(options.step) : '';
      if (this.query && options.selected !== undefined) this.query += '&selected=' + encodeURIComponent(options.selected);
      this.lookup();
    } else {
      this.historyId = options.id;
      this.lookup();
    }
    this.loadVoiceSetting();
  },

  async lookup() {
    this.setData({ loadingPoint: true, lookupError: '' });
    try {
      const topic = await request({ url: this.historyId
        ? '/app/tutor/conversations/' + encodeURIComponent(this.historyId) : this.pointUrl });
      if (this.closed) return;
      if (this.historyId && topic.lesson_point_id) {
        this.pointUrl = '/app/content/knowledge-points/' + encodeURIComponent(topic.lesson_point_id) + '/conversation';
      }
      this.setData({ id: topic.id || '', pointTitle: this.pointUrl ? topic.title : '',
        prompts: [this.query ? '这一步为什么' : '讲给我听', '举个例子', '考考我'] });
      await this.loadData(Math.max(1, Math.ceil((topic.message_count || 0) / 100)));
    } catch (err) {
      if (!this.closed) this.setData({ lookupError: err.message || '会话加载失败' });
    } finally {
      if (!this.closed) this.setData({ loadingPoint: false });
    }
  },

  restart() {
    if (this.data.sending || this.data.recording || this.data.loadingPoint || this.data.fetchingEarlier) return;
    this.historyId = null;
    this.query = '';
    this.openKey = null;
    this.fresh = true;
    this.pendingSend = null;
    this.setData({ messages: [], id: '', input: '', earlierPage: 0, prompts: ['讲给我听', '举个例子', '考考我'] });
  },

  async ensureConversation() {
    if (this.data.id || !this.pointUrl) return;
    this.openKey = this.openKey || createTraceContext().traceId;
    const topic = await request({ url: this.pointUrl, method: 'POST',
      data: { request_id: this.openKey, restart: !!this.fresh } });
    if (!this.closed) this.setData({ id: topic.id });
  },

  quick(event) {
    this.setData({ input: event.currentTarget.dataset.text });
    return this.send();
  },

  onHide() {
    this.cancelRecord();
  },

  onUnload() {
    this.cancelRecord();
    this.closed = true;
    if (audioContext) {
      audioContext.destroy();
      audioContext = null;
    }
  },

  async loadEarlier() {
    if (!this.data.earlierPage || this.data.fetchingEarlier || this.data.sending) return;
    this.setData({ fetchingEarlier: true });
    try { await this.loadData(this.data.earlierPage, true); }
    catch (err) { wx.showToast({ title: '更早消息加载失败', icon: 'none' }); }
    finally { if (!this.closed) this.setData({ fetchingEarlier: false }); }
  },

  async loadData(page = 1, prepend = false) {
    if (!this.data.id) return;
    const data = await request({
      url: `/app/tutor/conversations/${this.data.id}/messages`,
      data: { page, page_size: 100 }
    });
    if (this.closed) return;
    const items = data.items || [];
    this.setData({ messages: prepend ? items.concat(this.data.messages) : items, earlierPage: page - 1 },
      prepend ? undefined : this.scrollToBottom);
  },

  async loadVoiceSetting() {
    try {
      const setting = await request({ url: '/app/voice/settings' });
      this.setData({
        voiceProfileId: setting.voice_profile_id || null,
        autoPlay: !!setting.auto_play
      });
    } catch (err) {
      this.setData({ voiceProfileId: null, autoPlay: false });
    }
  },

  onInput(event) {
    this.setData({ input: event.detail.value });
  },

  scrollToBottom() {
    const index = Math.max(this.data.messages.length - 1, 0);
    this.setData({ scrollIntoView: `msg-${index}` });
  },

  startRecord(event) {
    if (this.closed || this.data.sending || active) return;
    const session = { page: this, touch: event.changedTouches[0].identifier };
    active = session;
    this.setData({ recording: true, recordHint: '正在开启话筒…' });
    wx.authorize({
      scope: 'scope.record',
      success: () => {
        if (active !== session) return;
        session.starting = true;
        recorder.start({
          duration: 60000,
          sampleRate: 16000,
          numberOfChannels: 1,
          encodeBitRate: 48000,
          format: 'mp3'
        });
      },
      fail: () => {
        if (active !== session) return;
        active = null;
        this.setData({ recording: false });
        wx.showToast({ title: '请允许录音权限', icon: 'none' });
      }
    });
  },

  endRecord(event) {
    if (!active || active.page !== this || active.released) return;
    if (event && !event.changedTouches.some(t => t.identifier === active.touch)) return;
    if (!active.starting) {
      active = null;
      this.setData({ recording: false });
      return;
    }
    active.released = true;
    if (!active.started) active.cancelled = true;
    this.setData({ recordHint: '正在结束录音…' });
    if (active.started) recorder.stop();
  },

  cancelRecord() {
    if (!active || active.page !== this) return;
    active.cancelled = true;
    this.endRecord();
  },

  async onRecordStop(res) {
    if (this.closed || !res.tempFilePath || this.data.sending) return;

    const localVoice = {
      id: `local-voice-${createTraceContext().traceId}`,
      role: 'user',
      content: '语音消息',
      metadata: {
        message_type: 'voice',
        audio: { url: res.tempFilePath, local: true }
      },
      created_at: new Date().toISOString()
    };
    this.setData({ messages: this.data.messages.concat(localVoice) }, this.scrollToBottom);
    await this.submitVoice(localVoice);
  },

  retryVoice(event) {
    if (this.data.sending || this.data.recording) return;
    const message = this.data.messages.find((item) => item.id === event.currentTarget.dataset.id);
    if (message && message.failed && message.metadata.audio.local) {
      return this.submitVoice(message);
    }
  },

  async submitVoice(localVoice) {
    this.setData({
      sending: true,
      messages: this.data.messages.map((item) => item.id === localVoice.id ? { ...item, failed: false } : item)
    });
    try {
      await this.ensureConversation();
      if (this.closed) return;
      const result = await sendVoiceMessage(this.data.id, localVoice.metadata.audio.url, localVoice.id, this.query);
      this.query = '';
      if (this.closed) return;
      const nextMessages = this.data.messages
        .filter((item) => ![localVoice.id, result.user_message.id, result.assistant_message.id].includes(item.id))
        .concat(result.user_message, result.assistant_message);
      this.setData({ messages: nextMessages }, this.scrollToBottom);
      this.maybeAutoPlay(result.assistant_message);
    } catch (err) {
      if (this.closed) return;
      wx.showToast({ title: err.message || '语音发送失败', icon: 'none' });
      this.setData({
        messages: this.data.messages.map((item) => item.id === localVoice.id ? { ...item, failed: true } : item)
      }, this.scrollToBottom);
    } finally {
      if (!this.closed) this.setData({ sending: false });
    }
  },

  async send() {
    const text = this.data.input.trim();
    if (!text || this.data.sending || this.data.recording) return;
    this.suggestionTicket = (this.suggestionTicket || 0) + 1;

    const userMessage = {
      id: `local-user-${Date.now()}`,
      role: 'user',
      content: text,
      metadata: { message_type: 'text' },
      created_at: new Date().toISOString()
    };
    this.setData({
      input: '',
      sending: true,
      messages: this.data.messages.concat(userMessage)
    }, this.scrollToBottom);

    try {
      await this.ensureConversation();
      if (this.closed) return;
      if (!this.pendingSend || this.pendingSend.text !== text || this.pendingSend.id !== this.data.id) {
        this.pendingSend = { id: this.data.id, text, key: createTraceContext().traceId };
      }
      const result = await sendMessage(this.data.id, text, this.pendingSend.key, this.query);
      this.query = '';
      this.pendingSend = null;
      const nextMessages = this.data.messages
        .filter((item) => item.id !== userMessage.id)
        .concat(result.user_message, result.assistant_message);
      this.setData({ messages: nextMessages }, this.scrollToBottom);
      this.maybeAutoPlay(result.assistant_message);
      if (!this.pointUrl && /以后|今后|记住|近期目标/.test(text)) void this.offerPreference();
    } catch (err) {
      wx.showToast({ title: err.message || '发送失败', icon: 'none' });
      this.setData({
        input: text,
        messages: this.data.messages.filter((item) => item.id !== userMessage.id)
      }, this.scrollToBottom);
    } finally {
      this.setData({ sending: false });
    }
  },

  async offerPreference() {
    const ticket = this.suggestionTicket;
    try {
      let state = await memoryRequest();
      for (let i = 0; state && (state.processing || []).includes(this.data.id); i++) {
        if (i >= 5) return;
        await new Promise(resolve => setTimeout(resolve, 500));
        if (this.closed || ticket !== this.suggestionTicket) return;
        state = await memoryRequest();
      }
      const item = proposals(state).find(c => c.conversationId === this.data.id);
      if (!item || this.closed || ticket !== this.suggestionTicket || this.data.recording || this.data.sending) return;
      const answer = await wx.showModal({
        title: item.title, content: item.text, confirmText: '记住', cancelText: '稍后'
      });
      if (!answer.confirm || this.closed) return;
      await memoryRequest('POST', '/candidates/' + item.id, { epoch: item.epoch, accept: true });
      wx.showToast({ title: '已记住', icon: 'success' });
    } catch {
      wx.showToast({ title: '请在学习记忆中确认', icon: 'none' });
    }
  },

  playMessageAudio(event) {
    const messageId = event.currentTarget.dataset.id || event.target.dataset.id;
    if (this.data.playingMessageId === messageId && audioContext) {
      audioContext.stop();
      audioContext.destroy();
      audioContext = null;
      this.setData({ playingMessageId: '', audioLoadingMessageId: '' });
      return;
    }

    const message = this.data.messages.find((item) => item.id === messageId);
    if (!message) return;
    this.playAudioForMessage(message);
  },

  maybeAutoPlay(message) {
    if (this.data.autoPlay) {
      this.playAudioForMessage(message);
    }
  },

  async playAudioForMessage(message) {
    const audioMeta = message.metadata && message.metadata.audio;
    const audioUrl = audioMeta && audioMeta.url;
    if (!audioUrl && message.role === 'assistant') {
      return this.speakFallback(message);
    }
    if (!audioUrl) return;

    this.setData({ playingMessageId: message.id, audioLoadingMessageId: message.id });
    try {
      let filePath = audioUrl;
      if (!audioMeta.local) {
        const audio = await downloadAudio(audioUrl);
        filePath = `${wx.env.USER_DATA_PATH}/message-${message.id}.mp3`;
        wx.getFileSystemManager().writeFileSync(filePath, audio);
      }
      this.playLocalFile(filePath, message.id);
    } catch (err) {
      wx.showToast({ title: err.message || '播放失败', icon: 'none' });
      reportTraceLog('error', 'miniapp message audio playback prepare failed', {
        path: '/pages/conversation/detail',
        method: 'PLAY',
        error: err,
        meta: {
          messageId: message.id,
          hasAudioUrl: !!audioUrl,
          audioUrl,
          audioSource: audioMeta && audioMeta.source
        }
      });
      this.setData({ playingMessageId: '', audioLoadingMessageId: '' });
    }
  },

  async speakFallback(message) {
    if (!message.content) return;
    this.setData({ playingMessageId: message.id, audioLoadingMessageId: message.id });
    try {
      const audio = await requestAudio('/app/voice/tts', {
        text: message.content,
        voice_profile_id: this.data.voiceProfileId
      });
      const filePath = `${wx.env.USER_DATA_PATH}/speech-${Date.now()}.mp3`;
      wx.getFileSystemManager().writeFileSync(filePath, audio);
      this.playLocalFile(filePath, message.id);
    } catch (err) {
      wx.showToast({ title: err.message || '播放失败', icon: 'none' });
      reportTraceLog('error', 'miniapp assistant tts fallback failed', {
        path: '/pages/conversation/detail',
        method: 'PLAY',
        error: err,
        meta: {
          messageId: message.id,
          textLength: message.content.length,
          voiceProfileId: this.data.voiceProfileId
        }
      });
      this.setData({ playingMessageId: '', audioLoadingMessageId: '' });
    }
  },

  playLocalFile(filePath, messageId) {
    if (audioContext) {
      audioContext.destroy();
    }
    audioContext = wx.createInnerAudioContext();
    audioContext.src = filePath;
    audioContext.onCanplay(() => {
      this.setData({ audioLoadingMessageId: '' });
    });
    audioContext.onPlay(() => {
      this.setData({ playingMessageId: messageId, audioLoadingMessageId: '' });
    });
    audioContext.onEnded(() => this.setData({ playingMessageId: '', audioLoadingMessageId: '' }));
    audioContext.onStop(() => this.setData({ playingMessageId: '', audioLoadingMessageId: '' }));
    audioContext.onError((err) => {
      reportTraceLog('error', 'miniapp inner audio playback failed', {
        path: '/pages/conversation/detail',
        method: 'PLAY',
        error: err,
        meta: {
          messageId,
          filePath,
          errMsg: err && err.errMsg,
          errCode: err && err.errCode
        }
      });
      wx.showToast({ title: '播放失败', icon: 'none' });
      this.setData({ playingMessageId: '', audioLoadingMessageId: '' });
    });
    audioContext.play();
  }
});
