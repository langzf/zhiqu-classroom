import { useEffect, useRef, useState } from 'react';
import { ArrowLeft, ArrowRight, MessageCircle, Volume2, Square, Star } from 'lucide-react';
import { useNavigate, useParams, useSearchParams } from 'react-router-dom';
import { pointLesson, pointError, lessonAudio, checkAnswer, type PointDetail, type CountRow } from '@/api/content';
import ChoiceList from '@/components/ChoiceList';
import { LessonBoard } from '@zhiqu/shared/lesson-board';
import './ChapterDetailPage.css';

function Diagram({ row }: { row?: CountRow }) {
  if (!row) return null;
  const left = row.direction === 'left';
  return <div className="lesson-diagram" role="img" aria-label={`共${row.count}个，星标在左起第${row.marked}个`}>
    {left && <ArrowRight />}
    {Array.from({ length: row.count }, (_, i) => <span key={i} className={i + 1 === row.marked ? 'marked' : ''}>
      {i + 1 === row.marked && <Star fill="currentColor" size={17} />}
    </span>)}
    {!left && <ArrowLeft />}
  </div>;
}

export function Component() {
  const { pointId = '' } = useParams();
  const [params, setParams] = useSearchParams();
  const navigate = useNavigate();
  const [data, setData] = useState<PointDetail>();
  const [failure, setFailure] = useState('');
  const [retry, setRetry] = useState(0);
  const [answer, setAnswer] = useState<{ correct: boolean; feedback: string; index: number }>();
  const [checking, setChecking] = useState(false);
  const [error, setError] = useState('');
  const [audio, setAudio] = useState<'loading' | 'playing'>();
  const player = useRef<HTMLAudioElement>();
  const ticket = useRef(0);
  const lesson = data?.lesson;
  const index = Math.max(0, Math.min(parseInt(params.get('step') || '0', 10) || 0, lesson?.steps.length || 0));
  const step = lesson?.steps[index];
  useEffect(() => {
    let live = true;
    setFailure('');
    setData(undefined);
    setAnswer(undefined);
    pointLesson(pointId).then(row => { if (live) setData(row); })
      .catch(err => { if (live) setFailure(pointError(err, '知识点暂时无法加载，请稍后重试。')); });
    return () => { live = false; };
  }, [pointId, retry]);

  function stop() {
    ticket.current++;
    if (player.current) {
      player.current.pause();
      URL.revokeObjectURL(player.current.src);
      player.current = undefined;
    }
  }
  useEffect(() => stop, []);
  async function listen() {
    stop();
    setError('');
    if (audio || !lesson) { setAudio(undefined); return; }
    const request = ticket.current;
    setAudio('loading');
    try {
      const blob = await lessonAudio(pointId, lesson.version, index);
      if (ticket.current !== request) return;
      const sound = new Audio(URL.createObjectURL(blob));
      player.current = sound;
      sound.onended = () => { if (ticket.current === request) { stop(); setAudio(undefined); } };
      await sound.play();
      if (ticket.current === request) setAudio('playing');
    } catch {
      if (ticket.current === request) {
        stop(); setAudio(undefined); setError('朗读暂不可用，可以继续阅读。');
      }
    }
  }
  async function check(selected: number) {
    if (!lesson || checking) return;
    setChecking(true);
    setError('');
    try {
      setAnswer({ ...await checkAnswer(pointId, lesson.version, selected), index: selected });
    } catch { setError('自测未确认，请刷新讲解再试。'); }
    finally { setChecking(false); }
  }
  function go(next: number) {
    stop(); setAudio(undefined); setError('');
    setParams({ step: String(next) }, { replace: true });
  }
  return <main className="chapter-detail-page page">
    <header className="ch-header">
      <button aria-label="返回" onClick={() => navigate(-1)}><ArrowLeft size={21} /></button>
      <h1>{data?.title || '知识点'}</h1>
      {data?.preview && <small>管理员预览</small>}
      {data && !data.preview && <button className="point-ask" onClick={() => navigate('/point/' + pointId + '/ask' +
        (lesson ? '?version=' + lesson.version + '&step=' + index +
          (!step && answer ? '&selected=' + answer.index : '') : ''))}>
        <MessageCircle size={17} />问 AI</button>}
    </header>
    {failure ? <div role="alert">{failure}<button onClick={() => setRetry(n => n + 1)}>重试</button></div> :
      !data ? <div className="spinner" /> : !lesson ? <p>{data.description || '暂无简介'}</p> :
        <section className="lesson-body">
          <p>{lesson.goal}</p>
          <nav>{[...lesson.steps.map((_, i) => '第 ' + (i + 1) + ' 步'), '自测'].map((title, i) =>
            <button key={i} aria-current={index === i ? 'step' : undefined} onClick={() => go(i)}>{title}</button>)}</nav>
          <h2>{step?.title || '随堂自测'}</h2>
          {step ? <>
            {step.board && <LessonBoard key={lesson.version + index} board={step.board} />}
            <Diagram row={step.row} /><p>{step.text}</p>
            {!data.preview && <button onClick={listen}>{audio ? <Square size={16} /> : <Volume2 size={18} />}
              {audio === 'playing' ? '停止' : audio ? '加载中' : '听讲解'}</button>}
          </> : <>
            <Diagram row={lesson.quiz.row} />
            <p>{lesson.quiz.question}</p>
            {lesson.quiz.options.map((option, i) =>
              data.preview ? <p key={i}>{option}</p> :
              <button key={i} className="lesson-option" disabled={checking} onClick={() => check(i)}
                aria-pressed={answer?.index === i}>{option}</button>)}
            {answer && <p role="status">{answer.correct ? '答对了！' : '再想想：'}{answer.feedback}</p>}
            <h3>记一记</h3><p>{lesson.summary}</p>
          </>}
          <div className="lesson-actions">
            {index > 0 && <button onClick={() => go(index - 1)}>上一步</button>}
            {step && <button className="next" onClick={() => go(index + 1)}>
              {index + 1 === lesson.steps.length ? (data.preview ? '预览自测' : '做自测') : '下一步'}<ArrowRight size={17} /></button>}
          </div>
          {error && <p role="alert">{error}</p>}
        </section>}
    {data && data.choices > 0 && <details className="lesson-tasks">
      <summary>关联练习 · {data.choices}</summary><ChoiceList pointId={pointId} />
    </details>}
  </main>;
}
