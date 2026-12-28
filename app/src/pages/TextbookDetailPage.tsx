import { useEffect, useState } from 'react';
import { useParams, useNavigate } from 'react-router-dom';
import { getTextbook } from '@/api/content';
import type { Textbook, Chapter } from '@zhiqu/shared';
import { SUBJECT_LABELS, gradeLabel } from '@zhiqu/shared';
import './TextbookDetailPage.css';

export function Component() {
  const { id } = useParams<{ id: string }>();
  const navigate = useNavigate();
  const [textbook, setTextbook] = useState<Textbook | null>(null);
  const [chapters, setChapters] = useState<Chapter[]>([]);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    if (!id) return;
    getTextbook(id)
      .then(tb => {
        setTextbook(tb);
        setChapters(tb.chapters);
      })
      .catch(() => navigate('/study', { replace: true }))
      .finally(() => setLoading(false));
  }, [id, navigate]);

  if (loading) {
    return <div className="loading-center"><div className="spinner" /></div>;
  }

  if (!textbook) {
    return <div className="empty-state">教材不存在</div>;
  }

  return (
    <div className="tb-detail-page page">
      <header className="tb-detail-header">
        <button className="back-btn" onClick={() => navigate('/study')}>←</button>
        <h1>{textbook.title}</h1>
      </header>

      <div className="tb-info">
        <span className="info-tag">{SUBJECT_LABELS[textbook.subject as keyof typeof SUBJECT_LABELS] ?? textbook.subject}</span>
        <span className="info-tag">{gradeLabel(textbook.grade_range)}</span>
      </div>

      <section className="tb-section">
        <h2>📖 章节 ({chapters.length})</h2>
        {chapters.length === 0 ? (
          <p className="empty-hint">暂无章节</p>
        ) : (
          <div className="chapter-list">
            {chapters.map((ch) => (
              <div
                key={ch.id}
                className="chapter-item"
                onClick={() => navigate(`/chapter/${ch.id}`)}
              >
                <span className="chapter-title">{ch.title}</span>
                <span className="chapter-arrow">›</span>
              </div>
            ))}
          </div>
        )}
      </section>

    </div>
  );
}

Component.displayName = 'TextbookDetailPage';
