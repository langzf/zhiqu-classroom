import { useEffect, useState } from 'react';
import './lesson-board.css';

export interface Board {
  scene: 'cards' | 'campus' | 'counters';
  cards: { label: string; caption: string; clue: string; count?: number;
    anchor?: 'sky' | 'grass' | 'left' | 'center' | 'right' }[];
}

function shuffled(size: number) {
  const order = Array.from({ length: size }, (_, i) => i);
  for (let i = size - 1; i > 0; i--) {
    const j = Math.floor(Math.random() * (i + 1));
    [order[i], order[j]] = [order[j], order[i]];
  }
  return order;
}

export function LessonBoard({ board }: { board: Board }) {
  const { cards, scene } = board;
  const [focus, setFocus] = useState(0);
  const [playing, play] = useState(false);
  const [rounds, setRounds] = useState<number[]>([]);
  const [turn, setTurn] = useState(0);
  const [wrong, setWrong] = useState<number>();
  const game = rounds.length > 0;
  const done = game && turn === cards.length;
  const target = game && !done ? rounds[turn] : focus;
  const card = cards[target];
  useEffect(() => {
    if (!playing) return;
    const timer = setTimeout(() => {
      if (focus + 1 < cards.length) setFocus(focus + 1);
      else play(false);
    }, 2300);
    return () => clearTimeout(timer);
  }, [playing, focus, cards.length]);

  function start(challenge: boolean) {
    setWrong(undefined); setTurn(0); setFocus(0);
    setRounds(challenge ? shuffled(cards.length) : []);
    play(!challenge);
  }
  function choose(i: number) {
    play(false);
    if (game && !done) {
      if (target !== i) { setWrong(i); return; }
      setWrong(undefined);
      setTurn(turn + 1);
    }
    setFocus(i);
  }

  return <div className="lesson-board">
    {scene === 'campus' && <div className="lesson-picture" role="img"
      aria-label="蓝天下的草地上，左边是黄衣女孩，中间是蓝衣男孩，右边是抱球的男孩">
      <span key={target} className={'lesson-pin pin-' + card.anchor}>
        {game && !done ? '?' : card.label}
      </span>
    </div>}
    {scene === 'counters' && <div className="lesson-dots" key={target} aria-label={card.count + ' 个圆点'}>
      {Array.from({ length: card.count || 0 }, (_, i) => <i key={i} style={{ animationDelay: i * 130 + 'ms' }} />)}
    </div>}
    <div className="board-prompt" role="status" key={target + ':' + turn}>
      {done ? '全部配对成功！' : game ? (turn ? '答对了！' : '') + (turn + 1) + '/' + cards.length + ' · ' + card.clue
        : card.label + ' · ' + card.caption}
    </div>
    <div className="board-choices">{cards.map((c, i) =>
      <button key={i} className={game && !done ? (wrong === i ? 'miss' : '') : focus === i ? 'focus' : ''}
        onClick={() => choose(i)}>{c.label}</button>)}</div>
    {wrong !== undefined && <div className="board-hint" role="status">再想想：{cards[wrong].label} · {cards[wrong].caption}</div>}
    <div className="board-controls">
      <button onClick={() => playing ? play(false) : start(false)}>{playing ? '暂停' : game ? '回看演示' : '播放演示'}</button>
      <button onClick={() => start(true)}>{game ? '再玩一次' : '玩配对'}</button>
    </div>
  </div>;
}
