import { useState, useEffect } from 'react';
import { useNavigate, useSearchParams } from 'react-router-dom';
import { listConversations, createConversation, teachingOptions, type TeachingOption } from '@/api/tutor';
import { Loading, Empty } from '@/components/Feedback';
import type { Conversation } from '@zhiqu/shared';
import { getChatSubjects } from '@/api/memory';
import '@/components/MemorySettings.css';
import './ChatPage.css';

export function Component() {
  const [params, setParams] = useSearchParams();
  const lesson = params.get('scope') === 'lesson';
  return <div style={{ padding: 'var(--spacing-lg)' }}>
    <h2 style={{ fontSize: 'var(--font-xl)', fontWeight: 600 }}>AI 辅导</h2>
    <nav className="chat-scopes" aria-label="会话类型">
      <button aria-pressed={!lesson} onClick={() => setParams({}, { replace: true })}>普通问答</button>
      <button aria-pressed={lesson} onClick={() => setParams({ scope: 'lesson' }, { replace: true })}>知识点答疑</button>
    </nav>
    <Threads key={String(lesson)} lesson={lesson} />
  </div>;
}

function Threads({ lesson }: { lesson: boolean }) {
  const navigate = useNavigate();
  const [conversations, setConversations] = useState<Conversation[]>([]);
  const [loading, setLoading] = useState(true);
  const [page, setPage] = useState(1);
  const [total, setTotal] = useState(0);
  const [failed, setFailed] = useState(false);
  const [retry, setRetry] = useState(0);
  const [creating, setCreating] = useState(false);
  const [subjects, setSubjects] = useState<Record<string, string>>({});
  const [subject, setSubject] = useState('');
  const [skills, setSkills] = useState<TeachingOption[]>([]);
  const [method, setMethod] = useState('');
  const [grade, setGrade] = useState('');
  const skill = skills.find(s => s.id === method);
  const needsGrade = !!skill?.grades.length;

  useEffect(() => {
    if (lesson) return;
    getChatSubjects().then(setSubjects).catch(() => {});
    teachingOptions().then(setSkills).catch(() => {});
  }, [lesson]);

  useEffect(() => {
    let live = true;
    setLoading(true);
    setFailed(false);
    listConversations({ scope: lesson ? 'lesson' : 'general', page, page_size: 20 })
      .then(res => {
        if (!live) return;
        setTotal(res.total);
        setConversations(previous => page === 1 ? res.items : [...previous, ...res.items]);
      })
      .catch(() => { if (live) setFailed(true); })
      .finally(() => { if (live) setLoading(false); });
    return () => { live = false; };
  }, [lesson, page, retry]);

  const handleNew = async () => {
    if (creating || (needsGrade && !grade)) return;
    setCreating(true);
    try {
      const topic = skill?.subject || subject;
      const label = skill?.title || subjects[subject];
      const conv = await createConversation({
        scene: 'free_chat', title: label ? label + ' · 新对话' : '新对话',
        context: topic || skill ? {
          subject: topic || undefined, teaching_skill: skill?.id, student_grade: needsGrade ? Number(grade) : undefined,
        } : undefined,
      });
      navigate(`/conversation/${conv.id}`);
    } catch {
      /* ignore */
    }
    setCreating(false);
  };

  return (
    <>
      {!lesson && <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 'var(--spacing-lg)', flexWrap: 'wrap', gap: 8 }}>
        {skills.length > 0 && (
          <select className="new-chat-subject" aria-label="教学方法" value={method} disabled={creating}
            onChange={event => { setMethod(event.target.value); setGrade(''); }}>
            <option value="">自动匹配</option>
            {skills.map(s => <option key={s.id} value={s.id}>{s.title}</option>)}
          </select>
        )}
        {skill && needsGrade && (
          <select className="new-chat-subject" aria-label="年级" value={grade} disabled={creating}
            onChange={event => setGrade(event.target.value)}>
            <option value="">选择年级</option>
            {skill.grades.map(g => <option key={g} value={g}>{g} 年级</option>)}
          </select>
        )}
        {!skill?.subject && Object.keys(subjects).length > 0 && (
          <select className="new-chat-subject" aria-label="新对话学科" value={subject} disabled={creating}
            onChange={event => setSubject(event.target.value)}>
            <option value="">自由问答</option>
            {Object.entries(subjects).map(([id, name]) => <option key={id} value={id}>{name}</option>)}
          </select>
        )}
        <button
          className="btn btn-primary"
          onClick={handleNew}
          disabled={creating || (needsGrade && !grade)}
          style={{ height: 36, fontSize: 'var(--font-sm)' }}
        >
          {creating ? '创建中...' : '+ 新对话'}
        </button>
      </div>}

      {conversations.length === 0 && !loading && !failed ? (
        <Empty text={lesson ? '暂无知识点答疑记录' : '还没有对话，开始第一次提问吧'} icon="💬" />
      ) : (
        conversations.map((conv) => (
          <div
            key={conv.id}
            className="card"
            onClick={() => navigate(`/conversation/${conv.id}`)}
            style={{ marginBottom: 'var(--spacing-md)', cursor: 'pointer' }}
          >
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
              <div>
                <div style={{ fontWeight: 500, marginBottom: 4 }}>
                  💬 {conv.title || '对话'}
                </div>
                <div style={{ fontSize: 'var(--font-xs)', color: 'var(--color-text-tertiary)' }}>
                  {lesson ? new Date(conv.updated_at).toLocaleString('zh-CN') + ' · ' + conv.message_count + ' 条消息' :
                   conv.scene === 'free_chat' ? '自由问答' :
                   conv.scene === 'concept_explain' ? '概念讲解' :
                   conv.scene === 'homework_help' ? '作业辅导' :
                   conv.scene === 'review_guide' ? '复习引导' :
                   conv.scene === 'error_analysis' ? '错题分析' : conv.scene}
                </div>
              </div>
              <span style={{ color: 'var(--color-text-tertiary)' }}>→</span>
            </div>
          </div>
        ))
      )}
      {loading ? <Loading /> : failed ? <button className="btn" onClick={() => setRetry(n => n + 1)}>加载失败，重试</button> :
        conversations.length < total && <button className="btn" onClick={() => setPage(n => n + 1)}>加载更多</button>}
    </>
  );
}

Component.displayName = 'ChatPage';
