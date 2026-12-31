import { useEffect, useState } from 'react';
import { useParams, useNavigate, useLocation } from 'react-router-dom';
import { ArrowLeft, MessageCircle, ChevronRight } from 'lucide-react';
import { listKnowledgePoints } from '@/api/content';
import type { KnowledgePoint } from '@zhiqu/shared';
import './ChapterDetailPage.css';

export function Component() {
  const { id = '' } = useParams();
  const navigate = useNavigate();
  const location = useLocation();
  const [points, setPoints] = useState<(KnowledgePoint & { has_lesson?: boolean })[]>();
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    let live = true;
    listKnowledgePoints(id).then(items => { if (live) setPoints(items); })
      .catch(() => { if (live) setFailed(true); });
    return () => { live = false; };
  }, [id]);
  const position = 'chapter-' + location.key;
  useEffect(() => {
    if (points) window.scrollTo(0, Number(sessionStorage.getItem(position)));
  }, [points, position]);
  function open(path: string) {
    sessionStorage.setItem(position, String(window.scrollY));
    navigate(path);
  }
  return <main className="chapter-detail-page page">
    <header className="ch-header">
      <button aria-label="返回" onClick={() => navigate(-1)}><ArrowLeft size={21} /></button>
      <h1>知识点</h1>
    </header>
    {failed ? <button onClick={() => window.location.reload()}>加载失败，重试</button>
      : !points ? <div className="spinner" /> : !points.length ? <p>暂无知识点</p> :
        points.map((point, index) => <div key={point.id} className="point-line">
          <button className="point-link" onClick={() => open('/point/' + point.id)}>
            <span>{index + 1}</span>
            <div>{point.title}<small>{point.has_lesson ? '看讲解' : '知识点简介'} <ChevronRight size={14} /></small></div>
          </button>
          <button className="point-ask" onClick={() => open('/point/' + point.id + '/ask')}>
            <MessageCircle size={17} />问 AI
          </button>
        </div>)}
  </main>;
}
