import { useEffect, useRef, useState } from 'react';
import { memoryRequest, type MemoryItem, type MemoryState } from '@/api/memory';
import './MemorySettings.css';

export function MemorySettings() {
  const [state, setState] = useState<MemoryState | null>(null);
  const [subject, setSubject] = useState('math');
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState('');
  const revision = useRef(0);

  useEffect(() => {
    if (busy) return;
    const refresh = () => {
      if (document.hidden) return;
      const ticket = ++revision.current;
      void memoryRequest().then(next => {
        if (ticket === revision.current) {
          setState(next);
          setNotice('');
        }
      }).catch(() => {});
    };
    if (!state) refresh();
    document.addEventListener('visibilitychange', refresh);
    return () => {
      ++revision.current;
      document.removeEventListener('visibilitychange', refresh);
    };
  }, [busy, state]);

  if (!state) return null;
  const { epoch, enabled, items, subjects, fields } = state;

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

  return (
    <section className="card memory-settings" aria-label="学习记忆">
      <label className="memory-row">
        <strong>学习记忆</strong>
        <input type="checkbox" role="switch" checked={enabled} disabled={busy}
          onChange={() => {
            if (!enabled && !window.confirm('允许助教在同一账号、同一学科的对话中使用你确认的偏好？讲解偏好保留90天，近期目标保留30天。')) return;
            void save('PATCH', '/settings', { epoch, enabled: !enabled });
          }} />
      </label>
      <p>仅用于本人同学科对话。关闭后暂停使用，已保存的偏好保留至到期。</p>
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
                <div>{field.label}{item && <small>{new Date(item.expires_at).toLocaleDateString()} 到期</small>}</div>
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
        {items.length > 0 && <button disabled={busy} onClick={() => {
          if (window.confirm('清空所有学科的学习记忆？聊天记录不会被删除。')) void save('DELETE', '?epoch=' + epoch);
        }}>清空全部</button>}
      </div>
    </section>
  );
}
