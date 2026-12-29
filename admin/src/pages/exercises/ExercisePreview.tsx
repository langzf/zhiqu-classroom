import { Button, Descriptions, Drawer, Space, Tag, Tooltip, Typography } from 'antd';
import { CheckOutlined, LeftOutlined, RightOutlined } from '@ant-design/icons';
import { EXERCISE_TYPE_LABELS, gradeLabel, SUBJECT_LABELS, type Subject } from '@zhiqu/shared';
import type { ExerciseRow } from '@/api/content';

export const typeLabels: Record<string, string> = { ...EXERCISE_TYPE_LABELS, choice: '单选题' };
const colors: Record<string, string> = { choice: 'geekblue', fill_blank: 'cyan', true_false: 'gold', short_answer: 'purple' };
export const levels = ['未标注', '简单', '较易', '中等', '较难', '困难'];

function level(row: ExerciseRow) {
  const n = Number(row.content_json.difficulty);
  return Number.isInteger(n) && n >= 1 && n <= 5 ? n : 0;
}

export function textOf(value: unknown): string {
  if (Array.isArray(value)) return value.map(textOf).join('；');
  if (typeof value === 'boolean') return value ? '正确' : '错误';
  if (value !== null && typeof value === 'object') {
    return Object.entries(value).map(([key, v]) => key + '：' + textOf(v)).join('；');
  }
  return String(value ?? '').trim();
}

export function TypeTag({ row }: { row: ExerciseRow }) {
  const kind = textOf(row.content_json.exercise_type);
  return <Tag bordered={false} color={colors[kind]}>{typeLabels[kind] ?? '其他'}</Tag>;
}

export function Difficulty({ row }: { row: ExerciseRow }) {
  const n = level(row);
  return <span className="bank-level" title={n ? `难度 ${n}/5` : undefined}>
    {!!n && <span aria-hidden="true" className={n < 3 ? 'easy' : n === 3 ? 'medium' : 'hard'}>
      {[1, 2, 3, 4, 5].map(i => <i key={i} className={i <= n ? 'on' : ''} />)}
    </span>}
    {levels[n]}
  </span>;
}

export function bookInfo(row: Pick<ExerciseRow, 'subject' | 'grade_range'>) {
  return [SUBJECT_LABELS[row.subject as Subject] ?? row.subject, gradeLabel(row.grade_range ?? '')].filter(Boolean).join(' · ');
}

interface Props {
  row: ExerciseRow;
  number: number;
  total: number;
  close: () => void;
  move: (offset: number) => void;
  review: () => void;
  filterBatch: (id: string) => void;
}

export default function ExercisePreview({ row, number, total, close, move, review, filterBatch }: Props) {
  const content = row.content_json;
  const options = Array.isArray(content.options) ? content.options : [];
  const answer = textOf(content.answer);
  const batch = textOf(content.batch_id);
  const choice = content.exercise_type === 'choice';

  return <Drawer open title="题目详情" width={580} onClose={close}
    extra={<Space>
      <Tooltip title="上一题"><Button aria-label="上一题" icon={<LeftOutlined />} disabled={number <= 1} onClick={() => move(-1)} /></Tooltip>
      <Typography.Text type="secondary">{number} / {total}</Typography.Text>
      <Tooltip title="下一题"><Button aria-label="下一题" icon={<RightOutlined />} disabled={number >= total} onClick={() => move(1)} /></Tooltip>
    </Space>}
    footer={choice && <Button type="primary" onClick={review}>审核分配</Button>}>
    <div className="bank-preview">
      <Space><TypeTag row={row} /><Difficulty row={row} /></Space>
      <h3>{textOf(content.question) || row.title}</h3>
      {options.map((v, i) => {
        const label = String.fromCharCode(65 + i);
        const correct = choice && answer.toUpperCase() === label;
        return <div key={i} className={correct ? 'option correct' : 'option'}>
          <b>{label}</b><span>{textOf(v).replace(/^[A-F][.、:：]\s*/, '')}</span>{correct && <CheckOutlined />}
        </div>;
      })}
      <h4>参考答案</h4>
      <p className="answer">{answer || '暂无答案'}</p>
      <h4>解析</h4>
      <p>{textOf(content.explanation) || '暂无解析'}</p>
      <Descriptions title="题目来源" size="small" column={1}>
        <Descriptions.Item label="教材">{row.book} · {bookInfo(row)}</Descriptions.Item>
        <Descriptions.Item label="章节">{row.chapter}</Descriptions.Item>
        <Descriptions.Item label="知识点">{row.knowledge_point}</Descriptions.Item>
        <Descriptions.Item label="生成模型">{row.llm_model || '未记录'}</Descriptions.Item>
        <Descriptions.Item label="创建时间">{new Date(row.created_at).toLocaleString('zh-CN')}</Descriptions.Item>
        {batch && <Descriptions.Item label="生成批次">
          <Button type="link" size="small" onClick={() => filterBatch(batch)}>查看同批题目 · {batch.slice(-8)}</Button>
        </Descriptions.Item>}
      </Descriptions>
    </div>
  </Drawer>;
}
