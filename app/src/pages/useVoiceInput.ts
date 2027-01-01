import { useEffect, useRef, useState, type ButtonHTMLAttributes } from 'react';
import { isAxiosError } from 'axios';
import { transcribeAudio } from '@/api/voice';

type Session = {
  key: number | string;
  recorder?: MediaRecorder;
  started?: number;
  timer?: number;
  upload?: AbortController;
};

function stop(session: Session) {
  window.clearTimeout(session.timer);
  const recorder = session.recorder;
  if (recorder && recorder.state !== 'inactive') recorder.stop();
  recorder?.stream.getTracks().forEach(track => track.stop());
}

export function useVoiceInput(disabled: boolean, append: (text: string) => void, error: (msg: string) => void) {
  const current = useRef<Session | null>(null);
  const [phase, setPhase] = useState<'idle' | 'starting' | 'recording' | 'transcribing'>('idle');

  function cancel() {
    const session = current.current;
    if (!session || session.upload) return;
    current.current = null;
    stop(session);
    setPhase('idle');
  }

  useEffect(() => {
    const onHide = () => { if (document.hidden) cancel(); };
    window.addEventListener('blur', cancel);
    document.addEventListener('visibilitychange', onHide);
    return () => {
      window.removeEventListener('blur', cancel);
      document.removeEventListener('visibilitychange', onHide);
      const session = current.current;
      current.current = null;
      if (session) {
        session.upload?.abort();
        stop(session);
      }
    };
  }, []);

  function release(key: Session['key']) {
    const session = current.current;
    if (!session || session.key !== key || session.upload) return;
    if (session.started === undefined || performance.now() - session.started < 500) {
      cancel();
      error('请按住话筒说话，松开后识别。');
      return;
    }
    session.upload = new AbortController();
    setPhase('transcribing');
    stop(session);
  }

  async function start(key: Session['key']) {
    if (disabled || current.current) return;
    if (!navigator.mediaDevices?.getUserMedia || !window.MediaRecorder) {
      error('无法使用话筒，请用支持录音的浏览器打开 HTTPS 页面。');
      return;
    }
    const session: Session = { key };
    current.current = session;
    setPhase('starting');
    error('');
    let stream: MediaStream | undefined;
    try {
      stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      if (current.current !== session) {
        stream.getTracks().forEach(track => track.stop());
        return;
      }
      const recorder = new MediaRecorder(stream);
      session.recorder = recorder;
      const chunks: Blob[] = [];
      recorder.ondataavailable = e => { if (e.data.size) chunks.push(e.data); };
      recorder.onerror = () => {
        if (current.current !== session) return;
        current.current = null;
        stop(session);
        setPhase('idle');
        error('录音中断，请重新录音。');
      };
      recorder.onstop = async () => {
        if (current.current !== session) return;
        try {
          if (!session.upload || !chunks.length) {
            error('没有录到声音，请重新录音。');
            return;
          }
          const file = new Blob(chunks, { type: recorder.mimeType || chunks[0].type });
          const result = await transcribeAudio(file, session.upload.signal);
          if (current.current !== session) return;
          const text = result.text?.trim();
          if (text) append(text);
          else error('没听清，请靠近话筒重新录音。');
        } catch (err) {
          if (current.current !== session) return;
          const message = isAxiosError(err) && err.response?.data?.message;
          error(typeof message === 'string' && /[\u4e00-\u9fff]/.test(message)
            ? message : '语音识别失败，请检查网络或稍后重试。');
        } finally {
          if (current.current === session) {
            current.current = null;
            stop(session);
            setPhase('idle');
          }
        }
      };
      recorder.start();
      session.started = performance.now();
      session.timer = window.setTimeout(() => release(key), 60_000);
      setPhase('recording');
    } catch (err) {
      stream?.getTracks().forEach(track => track.stop());
      if (current.current !== session) return;
      cancel();
      error(err instanceof DOMException && err.name === 'NotAllowedError'
        ? '请在浏览器中允许使用麦克风，再按住话筒说话。' : '无法启动录音，请检查麦克风。');
    }
  }

  const button: ButtonHTMLAttributes<HTMLButtonElement> = {
    onPointerDown(e) {
      if (!e.isPrimary || e.button !== 0 || disabled || current.current) return;
      e.currentTarget.setPointerCapture(e.pointerId);
      void start(e.pointerId);
    },
    onPointerUp: e => release(e.pointerId),
    onPointerCancel: e => { if (current.current?.key === e.pointerId) cancel(); },
    onLostPointerCapture: e => { if (current.current?.key === e.pointerId) cancel(); },
    onContextMenu: e => e.preventDefault(),
    onKeyDown(e) {
      if (e.key === 'Escape') cancel();
      if (e.key !== ' ' && e.key !== 'Enter') return;
      e.preventDefault();
      if (!e.repeat) void start(e.key);
    },
    onKeyUp: e => release(e.key),
    onBlur: () => { if (typeof current.current?.key === 'string') cancel(); },
  };
  const status = { idle: '', starting: '正在开启话筒…', recording: '正在录音，松开识别', transcribing: '正在识别语音…' };
  return { button, status: status[phase], recording: phase === 'starting' || phase === 'recording',
    transcribing: phase === 'transcribing' };
}
