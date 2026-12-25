import { useEffect, useRef, useState } from 'react';
import { memoryRequest, type Candidate, type MemoryItem, type MemoryState } from '@/api/memory';
import './MemorySettings.css';

export function MemorySettings({ conversationId }: { conversationId?: string }) {
  const [state, setState] = useState<MemoryState | null>(null);
  const [subject, setSubject] = useState('math');
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState('');
  const revision = useRef(0);
  const prompt = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (conversationId && state?.candidates?.some(c => c.conversation_id === conversationId)) {
      prompt.current?.scrollIntoView({ block: 'nearest' });
    }
  }, [conversationId, state]);

  useEffect(() => {
    if (busy) return;
    let timer: ReturnType<typeof setTimeout> | undefined;
    const refresh = () => {
      if (document.hidden) return;
      clearTimeout(timer);
      const ticket = ++revision.current;
      const check = async (remaining: number) => {
        if (ticket !== revision.current || document.hidden) return;
        const next = await memoryRequest();
        if (ticket !== revision.current) return;
        if (next?.processing?.length && (!conversationId || next.processing.includes(conversationId))) {
          if (remaining) {
            timer = setTimeout(() => void check(remaining - 1).catch(() => {}), 500);
            return;
          }
          setState({ ...next, candidates: [] });
          setNotice('偏好建议仍在处理，请稍后在学习记忆中查看');
          return;
        }
        setState(next);
        setNotice('');
      };
      void check(5).catch(() => {});
    };
    if (!state) refresh();
    document.addEventListener('visibilitychange', refresh);
    return () => {
      ++revision.current;
      clearTimeout(timer);
      document.removeEventListener('visibilitychange', refresh);
    };
  }, [busy, state, conversationId]);

  if (!state) return null;
  const { epoch, enabled, items, subjects, fields } = state;
  const pending = (state.candidates ?? []).filter(c => !conversationId || c.conversation_id === conversationId);

  async function save(method: string, suffix: string, body?: object) {
    if (busy) return;
    ++revision.current;
    setBusy(true);
    setNotice('');
    try {
      setState(await memoryRequest(method, suffix, body));
      setNotice('已更新');
    } catch {
      try {
        setState(await memoryRequest());
        setNotice('未保存，已重新加载，请检查后再试');
      } catch {
        setNotice('暂时无法更新，请稍后重试');
      }
    } finally {
      setBusy(false);
    }
  }

  function change(key: string, value: string, item?: MemoryItem) {
    if (!value) return;
    const field = fields[key];
    if (!window.confirm('记住' + subjects[subject] + '偏好「' + field.options[value] + '」' + field.days + '天？')) return;
    void save(item ? 'PATCH' : 'POST', item ? '/' + item.id : '', {
      epoch, subject, key, value, version: item?.version,
    });
  }

  function suggestion(candidate: Candidate) {
    const field = fields[candidate.key];
    const current = items.find(i => i.subject === candidate.subject && i.key === candidate.key);
    const suffix = '/candidates/' + candidate.id;
    return (
      <div className="memory-suggestion" key={candidate.id}>
        <strong>{subjects[candidate.subject]} · {field.label}</strong>
        <div>记住「{field.options[candidate.value]}」{field.days} 天？</div>
        {current && <small>将替换「{field.options[current.value]}」</small>}
        <div className="memory-row">
          <small>来自本人的聊天 · {new Date(candidate.expires_at).toLocaleDateString()} 前确认</small>
          <button disabled={busy} onClick={() => void save('POST', suffix, { epoch, accept: false })}>忽略</button>
          <button disabled={busy} onClick={() => void save('POST', suffix, { epoch, accept: true })}>确认记住</button>
        </div>
      </div>
    );
  }

  if (conversationId) return (
    <div className="memory-settings" aria-live="polite" ref={prompt}>
      {pending.map(suggestion)}
      {notice && <small>{notice}</small>}
    </div>
  );

  return (
    <section className="card memory-settings" aria-label="学习记忆">
      <label className="memory-row">
        <strong>学习记忆</strong>
        <input type="checkbox" role="switch" checked={enabled} disabled={busy}
          onChange={() => {
            if (!enabled && !window.confirm('同账号同学科可使用你确认的偏好。讲解偏好保留90天，近期目标30天。文字对话的主题摘要仅用于当前会话，删除会话或关闭学习记忆后清除。是否开启？')) return;
            void save('PATCH', '/settings', { epoch, enabled: !enabled });
          }} />
      </label>
      <p>偏好仅用于本人同学科对话，主题摘要只用于原会话。关闭后清除摘要和待确认项，已保存的偏好暂停使用、保留至到期。</p>
      {enabled && (state.extract_available || state.suggestions) && (
        <label className="memory-row">
          <span>从聊天中建议偏好</span>
          <input type="checkbox" role="switch" checked={state.suggestions} disabled={busy}
            onChange={() => {
              if (!window.confirm(state.suggestions ? '停止建议并清除所有待确认项？'
                : '仅从今后的学科文字对话识别明确偏好，待确认项保留7天，确认后才会使用。')) return;
              void save('PUT', '/suggestions', { epoch, enabled: !state.suggestions });
            }} />
        </label>
      )}
      {pending.map(suggestion)}
      {(enabled || items.length > 0) && (
        <>
          <label className="memory-row">学科
            <select value={subject} onChange={e => setSubject(e.target.value)} disabled={busy}>
              {Object.entries(subjects).map(([id, name]) => (
                <option key={id} value={id}>{name}{items.some(m => m.subject === id) ? ' · 已记住' : ''}</option>
              ))}
            </select>
          </label>
          {Object.entries(fields).map(([key, field]) => {
            const item = items.find(m => m.subject === subject && m.key === key);
            if (!enabled && !item) return null;
            return (
              <div key={key} className="memory-row">
                <div>{field.label}{item && <small>{item.source === 'chat' ? '聊天确认' : '本人设置'} · {new Date(item.expires_at).toLocaleDateString()} 到期</small>}</div>
                <select aria-label={field.label} disabled={busy || !enabled} value={item?.value ?? ''}
                  onChange={e => change(key, e.target.value, item)}>
                  <option value="" disabled>未设置</option>
                  {Object.entries(field.options).map(([value, label]) => (
                    <option value={value} key={value}>{label}</option>
                  ))}
                </select>
                {item && (
                  <button disabled={busy} aria-label={'忘记' + field.label} onClick={() => {
                    if (window.confirm('忘记这条' + subjects[subject] + '偏好？')) void save('DELETE', '/' + item.id + '?epoch=' + epoch);
                  }}>忘记</button>
                )}
              </div>
            );
          })}
        </>
      )}
      <div className="memory-row">
        <small role="status">{notice || ('已保存 ' + items.length + ' 条')}</small>
        {(enabled || items.length > 0 || pending.length > 0) && <button disabled={busy} onClick={() => {
          if (window.confirm('清空所有学科的学习记忆？聊天记录不会被删除。')) void save('DELETE', '?epoch=' + epoch);
        }}>清空全部</button>}
      </div>
    </section>
  );
}
