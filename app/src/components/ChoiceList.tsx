import { useEffect, useState } from 'react';
import { answerChoice, listChoices, type Choice } from '@/api/learning';
import { Empty, Loading } from './Feedback';
import './ChoiceList.css';

const letters = 'ABCDEF';

function Question({ item, refresh }: { item: Choice; refresh: () => void }) {
  const [result, setResult] = useState<Choice>();
  const [selected, select] = useState<number>();
  const [busy, setBusy] = useState(false);
  const [failed, setFailed] = useState(false);
  const row = result ?? item;
  const graded = row.correct_index !== undefined;
  const picked = row.selected_index ?? selected;
  async function submit() {
    if (busy || graded || selected === undefined) return;
    setBusy(true);
    setFailed(false);
    try {
      setResult(await answerChoice(row.id, selected));
    } catch {
      setFailed(true);
    } finally {
      setBusy(false);
    }
  }
  return <article className="card choice">
    <small>{row.title}</small>
    <fieldset disabled={busy || graded}>
      <legend>{row.question}</legend>
      {row.options.map((text, index) => (
        <label key={index} className={row.correct_index === index ? 'correct' : picked === index ? 'picked' : ''}>
          <input type="radio" name={row.id} checked={picked === index} onChange={() => select(index)} />
          <span>{letters[index]}. {text}</span>
        </label>
      ))}
    </fieldset>
    {row.correct_index !== undefined ?
      <div aria-live="polite">
        <strong>{row.selected_index === row.correct_index ? '回答正确' : '正确答案：' + letters[row.correct_index]}</strong>
        <p>{row.explanation}</p>
      </div> :
      <button className="btn btn-primary" disabled={busy || selected === undefined} onClick={submit}>
        {busy ? '提交中' : '提交答案'}
      </button>}
    {failed && <div role="alert">提交未确认，请刷新核对。<button className="btn" onClick={refresh}>刷新</button></div>}
  </article>;
}

export default function ChoiceList({ pointId }: { pointId?: string }) {
  const [items, setItems] = useState<Choice[]>([]);
  const [page, setPage] = useState(1);
  const [pages, setPages] = useState(1);
  const [loading, setLoading] = useState(true);
  const [failed, setFailed] = useState(false);
  const [revision, setRevision] = useState(0);
  const refresh = () => setRevision(n => n + 1);
  useEffect(() => {
    let active = true;
    setLoading(true);
    setFailed(false);
    listChoices(page, pointId).then(data => {
      if (!active) return;
      setItems(data.items);
      setPages(Math.ceil(data.total / data.page_size));
    }).catch(() => { if (active) setFailed(true); })
      .finally(() => { if (active) setLoading(false); });
    return () => { active = false; };
  }, [page, revision, pointId]);
  if (loading) return <Loading />;
  if (failed) return <button className="btn" onClick={refresh}>加载失败，重试</button>;
  if (!items.length && page === 1) return <Empty text="暂无单选练习" />;
  return <>
    {items.map(item => <Question key={item.id} item={item} refresh={refresh} />)}
    {(pages > 1 || page > 1) && <div className="choice-nav">
      <button className="btn" disabled={page === 1} onClick={() => setPage(page - 1)}>上一页</button>
      {page} / {pages}
      <button className="btn" disabled={page >= pages} onClick={() => setPage(page + 1)}>下一页</button>
    </div>}
  </>;
}
