import { useEffect, useRef, useState } from 'react';
import { useParams, useNavigate, useSearchParams } from 'react-router-dom';
import { getConversation, listMessages, sendMessageStream } from '@/api/tutor';
import { getVoiceSetting, synthesizeSpeech, transcribeAudio } from '@/api/voice';
import { createTraceContext, reportTraceLog } from '@/api/trace';
import type { Conversation, Message } from '@zhiqu/shared';
import { TutorReply } from '@zhiqu/shared/tutor-reply';
import { MemorySettings } from '@/components/MemorySettings';
import { pointChat, pointError } from '@/api/content';
import { Mic, Square, Send, LoaderCircle } from 'lucide-react';
import './ChapterDetailPage.css';
import './ConversationPage.css';

export function Component() {
  const { id: routeId, pointId } = useParams();
  const [id, setId] = useState(routeId);
  const [pointTitle, setPointTitle] = useState('');
  const [params] = useSearchParams();
  const [lookupError, setLookupError] = useState('');
  const restart = useRef(false);
  const opening = useRef(createTraceContext().traceId);
  const stepQuery = useRef(pointId && params.has('version') && params.has('step')
    ? '?' + new URLSearchParams({version: params.get('version')!, step: params.get('step')!,
      ...(params.has('selected') ? {selected: params.get('selected')!} : {}) }) : '');
  const navigate = useNavigate();
  const [conv, setConv] = useState<Conversation | null>(null);
  const [messages, setMessages] = useState<Message[]>([]);
  const [input, setInput] = useState('');
  const [sending, setSending] = useState(false);
  const [sendError, setSendError] = useState('');
  const [suggestionKey, setSuggestionKey] = useState('');
  const [loading, setLoading] = useState(true);
  const [streamingText, setStreamingText] = useState('');
  const [voiceProfileId, setVoiceProfileId] = useState<string | null>(null);
  const [autoPlayVoice, setAutoPlayVoice] = useState(false);
  const [recording, setRecording] = useState(false);
  const [transcribing, setTranscribing] = useState(false);
  const [speakingMessageId, setSpeakingMessageId] = useState<string | null>(null);
  const bottomRef = useRef<HTMLDivElement>(null);
  const pendingSend = useRef<{ id: string; text: string; key: string; transcript: boolean } | null>(null);
  const transcript = useRef(false);
  const mediaRecorderRef = useRef<MediaRecorder | null>(null);
  const audioChunksRef = useRef<Blob[]>([]);
  const audioUrlRef = useRef<string | null>(null);

  useEffect(() => {
    let live = true;
    async function load() {
      const topic = pointId ? await pointChat(pointId) : null;
      if (!live) return;
      const id = topic?.id || routeId;
      setId(id);
      setPointTitle(topic?.title || '');
      if (!id) return;
      const page = Math.max(1, Math.ceil((topic?.message_count || 0) / 100));
      const [c, paginated] = await Promise.all([getConversation(id), listMessages(id, { page, page_size: 100 })]);
      if (page > 1 && paginated.items.length < 20) {
        const earlier = await listMessages(id, { page: page - 1, page_size: 100 });
        paginated.items = [...earlier.items, ...paginated.items].slice(-100);
      }
      if (live) {
        setConv(c);
        if (!Array.isArray(paginated.items)) {
          reportTraceLog('error', 'frontend invalid messages payload', {
            path: `/conversation/${id}`,
            meta: {
              app: 'student',
              conversationId: id,
              payloadType: typeof paginated,
              payloadKeys: paginated && typeof paginated === 'object' ? Object.keys(paginated).join(',') : '',
              itemsType: typeof paginated.items,
            },
          });
        }
        setMessages(Array.isArray(paginated.items) ? paginated.items : []);
      }
    }
    setLookupError('');
    load().catch(err => {
      if (live) setLookupError(pointId ? pointError(err, '暂时无法打开知识点会话。') : '暂时无法打开对话。');
    })
      .finally(() => { if (live) setLoading(false); });
    return () => { live = false; };
  }, [routeId, pointId]);

  useEffect(() => {
    getVoiceSetting()
      .then((setting) => {
        setVoiceProfileId(setting.voice_profile_id);
        setAutoPlayVoice(setting.auto_play);
      })
      .catch(() => {
        setVoiceProfileId(null);
        setAutoPlayVoice(false);
      });
  }, []);

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: 'smooth' });
  }, [messages, streamingText, sending]);

  useEffect(() => {
    return () => {
      mediaRecorderRef.current?.stream.getTracks().forEach((track) => track.stop());
      if (audioUrlRef.current) {
        URL.revokeObjectURL(audioUrlRef.current);
      }
    };
  }, []);

  async function playAssistantText(text: string, messageId: string) {
    if (!text.trim()) return;
    setSpeakingMessageId(messageId);
    try {
      const audio = await synthesizeSpeech(text, voiceProfileId);
      if (audioUrlRef.current) {
        URL.revokeObjectURL(audioUrlRef.current);
      }
      audioUrlRef.current = URL.createObjectURL(audio);
      const player = new Audio(audioUrlRef.current);
      player.onended = () => setSpeakingMessageId(null);
      player.onerror = () => setSpeakingMessageId(null);
      await player.play();
    } catch (err) {
      console.error('play voice failed', err);
      setSendError('朗读失败，请稍后重试。');
      setSpeakingMessageId(null);
    }
  }

  async function handleVoiceInput() {
    if (recording) {
      mediaRecorderRef.current?.stop();
      return;
    }
    if (sending || transcribing) return;

    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      const recorder = new MediaRecorder(stream);
      audioChunksRef.current = [];
      mediaRecorderRef.current = recorder;

      recorder.ondataavailable = (event) => {
        if (event.data.size > 0) {
          audioChunksRef.current.push(event.data);
        }
      };
      recorder.onstop = async () => {
        stream.getTracks().forEach((track) => track.stop());
        setRecording(false);
        const audio = new Blob(audioChunksRef.current, { type: recorder.mimeType || 'audio/webm' });
        if (!audio.size) return;
        setTranscribing(true);
        try {
          const result = await transcribeAudio(audio);
          if (result.text) {
            transcript.current = true;
            setInput((prev) => `${prev}${prev ? ' ' : ''}${result.text}`);
          }
        } catch (err) {
          console.error('transcribe voice failed', err);
          setSendError('语音识别失败，请重新录音或输入文字。');
        } finally {
          setTranscribing(false);
        }
      };

      recorder.start();
      setRecording(true);
    } catch (err) {
      console.error('start recording failed', err);
      setRecording(false);
    }
  }

  async function handleSend(quick?: string) {
    const text = (quick || input).trim();
    if (!text || sending || transcribing || recording) return;
    if (quick) transcript.current = false;
    let target = id;
    if (!target && pointId) {
      setSending(true);
      try {
        const topic = await pointChat(pointId, { request_id: opening.current, restart: restart.current });
        if (!topic.id) throw new Error();
        target = topic.id;
        setId(target);
      } catch (err) {
        setSending(false);
        setInput(text);
        setSendError(pointError(err, '暂时无法打开知识点会话，请稍后重试。'));
        return;
      }
    }
    if (!target) return;
    if (pendingSend.current?.id !== target || pendingSend.current.text !== text ||
        pendingSend.current.transcript !== transcript.current) {
      pendingSend.current = { id: target, text, key: createTraceContext().traceId, transcript: transcript.current };
    }
    const requestKey = pendingSend.current.key;
    const fromVoice = pendingSend.current.transcript;
    setSuggestionKey('');
    setSendError('');
    setInput('');
    setSending(true);
    setStreamingText('');

    const conversationId = target;
    const tempUserMsg: Message = {
      id: `temp-user-${Date.now()}`,
      conversation_id: conversationId,
      role: 'user',
      content: text,
      token_count: null,
      created_at: new Date().toISOString(),
    };
    setMessages((prev) => [...prev, tempUserMsg]);

    await sendMessageStream(
      conversationId,
      text,
      (chunk) => {
        setStreamingText((prev) => prev + chunk);
      },
      (fullText) => {
        stepQuery.current = '';
        pendingSend.current = null;
        transcript.current = false;
        const aiMsg: Message = {
          id: `ai-${Date.now()}`,
          conversation_id: conversationId,
          role: 'assistant',
          content: fullText,
          token_count: null,
          created_at: new Date().toISOString(),
        };
        setMessages((prev) => [...prev, aiMsg]);
        if (!fromVoice && /以后|今后|记住|近期目标/.test(text)) setSuggestionKey(requestKey);
        setStreamingText('');
        setSending(false);
        if (autoPlayVoice) {
          void playAssistantText(fullText, aiMsg.id);
        }
      },
      (error) => {
        setSendError(error.message.startsWith('讲解已更新') ? error.message : error.message.startsWith('当前问题和最近对话过长')
          ? '当前问题和最近对话过长，请缩短问题或新建对话。'
          : '消息未发送成功，请稍后重试。');
        setMessages((prev) => prev.filter((m) => m.id !== tempUserMsg.id));
        setInput(text);
        setStreamingText('');
        setSending(false);
      },
      requestKey,
      fromVoice ? 'transcript' : 'text',
      stepQuery.current,
    );
  }

  if (loading) {
    return <div className="loading-center"><div className="spinner" /></div>;
  }

  if (lookupError) return <div className="chapter-detail-page">
    <button onClick={() => navigate(-1)}>返回</button>
    <p role="alert">{lookupError}</p>
    <button onClick={() => window.location.reload()}>重新加载</button>
  </div>;
  const safeMessages = Array.isArray(messages) ? messages : [];

  return (
    <div className="conversation-page">
      <header className="conv-header">
        <button className="back-btn" onClick={() => pointId ? navigate(-1) : navigate('/chat')}>返回</button>
        <h1>{pointId ? '正在问：' + pointTitle : conv?.title || '对话'}</h1>
        {pointId && id && <button disabled={sending || recording || transcribing} onClick={() => {
          restart.current = true;
          opening.current = createTraceContext().traceId;
          setId(undefined); setMessages([]); setSendError(''); setInput(''); setSuggestionKey('');
          pendingSend.current = null; transcript.current = false;
        }}>新对话</button>}
      </header>

      <div className="message-list">
        {safeMessages.length === 0 && (
          <div className="empty-hint">开始你的第一句提问吧</div>
        )}
        {safeMessages.map((msg) => (
          <div key={msg.id} className={`msg-bubble ${msg.role}`}>
            <div className="msg-role">
              {msg.role === 'user' ? '我' : 'AI'}
              {msg.role === 'assistant' && (
                <button
                  type="button"
                  className="speak-btn"
                  onClick={() => playAssistantText(msg.content, msg.id)}
                  disabled={speakingMessageId === msg.id}
                >
                  {speakingMessageId === msg.id ? '播放中' : '播放'}
                </button>
              )}
            </div>
            {msg.role === 'assistant' ? <TutorReply text={msg.content} /> : (
              <div className="msg-content">{msg.content}</div>
            )}
          </div>
        ))}
        {sending && (
          <div className="msg-bubble assistant streaming">
            <div className="msg-role">AI</div>
            <TutorReply text={streamingText} streaming />
          </div>
        )}
        {id && suggestionKey && !sending && <MemorySettings key={suggestionKey} conversationId={id} />}
        <div ref={bottomRef} />
      </div>

      {pointId && !sending && !input && !recording && !transcribing && <div className="ask-actions">
        {[stepQuery.current ? '这一步为什么' : '讲给我听', '举个例子', '考考我'].map(q =>
          <button key={q} onClick={() => handleSend(q)}>{q}</button>)}
      </div>}
      {sendError && <div className="send-error" role="alert">{sendError}</div>}
      <div className="input-bar">
        <button
          type="button"
          className={`voice-btn ${recording ? 'recording' : ''}`}
          onClick={handleVoiceInput}
          disabled={sending || transcribing}
          title={recording ? '停止录音' : '语音输入'}
        >
          {recording ? <Square size={18} /> : transcribing ? <LoaderCircle size={18} /> : <Mic size={20} />}
        </button>
        <input
          value={input}
          onChange={e => {
            setSendError('');
            if (!e.target.value) transcript.current = false;
            setInput(e.target.value);
          }}
          onKeyDown={(e) => e.key === 'Enter' && !e.shiftKey && handleSend()}
          placeholder={transcribing ? '正在识别语音...' : '输入你的问题...'}
          disabled={sending || transcribing || recording}
        />
        <button aria-label="发送" onClick={() => handleSend()} disabled={sending || transcribing || recording || !input.trim()}>
          {sending ? <LoaderCircle size={18} /> : <Send size={18} />}
        </button>
      </div>
    </div>
  );
}

Component.displayName = 'ConversationPage';
