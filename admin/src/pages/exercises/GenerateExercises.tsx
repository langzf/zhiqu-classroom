import { useEffect, useRef, useState } from 'react';
import { Alert, Button, Checkbox, Col, Form, InputNumber, Modal, Progress, Row, Segmented, Select, Space, Typography } from 'antd';
import { ReloadOutlined } from '@ant-design/icons';
import { EXERCISE_TYPE_LABELS, EXERCISE_TYPES, gradeLabel, type ExerciseType } from '@zhiqu/shared';
import {
  bookTopics, contentError, exerciseBooks, exerciseJob, generateExercises, retryExercises,
  type BookTopic, type ExerciseBook, type ExerciseJob, type ExercisePlan,
} from '@/api/content';

type Props = { open: boolean; close: () => void; refresh: () => void; filterBatch: (id: string) => void };
const defaults: ExercisePlan = { scope: 'book', ids: [], unit: 'total', count: 5, exercise_types: null, difficulty: 3 };
const modes = [
  { value: 'auto', label: '按知识点智能选题型' }, { value: 'custom', label: '指定题型' },
];
const typeOptions = EXERCISE_TYPES.map(value => ({
  value, label: value === 'choice' ? '单选题' : EXERCISE_TYPE_LABELS[value],
}));
const scopes = [
  { value: 'book', label: '整本教材' }, { value: 'chapter', label: '按章节' }, { value: 'point', label: '按知识点' },
];
const units = [
  { value: 'total', label: '总题数' }, { value: 'chapter', label: '每章题数' }, { value: 'point', label: '每个知识点题数' },
];

export default function GenerateExercises({ open, close, refresh, filterBatch }: Props) {
  const [books, setBooks] = useState<ExerciseBook[]>([]);
  const [book, setBook] = useState<string>();
  const lastBook = useRef<string>();
  const [topics, setTopics] = useState<BookTopic[]>([]);
  const [plan, setPlan] = useState(defaults);
  const [job, setJob] = useState<ExerciseJob | null>(null);
  const [loading, setLoading] = useState(false);
  const [sending, setSending] = useState(false);
  const [error, setError] = useState('');
  const [revision, reload] = useState(0);
  const requestId = useRef<string>();
  const active = job?.state === 'queued' || job?.state === 'running';
  const refreshRef = useRef(refresh);
  refreshRef.current = refresh;

  useEffect(() => {
    if (!open) return;
    let live = true;
    setError('');
    setLoading(true);
    exerciseBooks().then(rows => {
      if (!live) return;
      setBooks(rows);
      const next = rows.some(b => b.id === lastBook.current) ? lastBook.current : rows[0]?.id;
      if (next !== lastBook.current) {
        lastBook.current = next;
        requestId.current = undefined;
        setPlan(defaults);
        setJob(null);
        setBook(next);
      }
      if (!next) setLoading(false);
    }).catch(() => {
      if (live) { setError('教材加载失败'); setLoading(false); }
    });
    return () => { live = false; };
  }, [open, revision]);

  useEffect(() => {
    if (!open || !book) return;
    let live = true;
    setLoading(true);
    setTopics([]);
    setError('');
    Promise.all([bookTopics(book), exerciseJob(book)]).then(([rows, next]) => {
      if (!live) return;
      setTopics(rows);
      setJob(next);
    }).catch(() => { if (live) setError('出题范围加载失败'); })
      .finally(() => { if (live) setLoading(false); });
    return () => { live = false; };
  }, [book, open, revision]);

  useEffect(() => {
    if (!active || !book) return;
    let live = true;
    let timer: ReturnType<typeof setTimeout>;
    async function poll() {
      try {
        const next = await exerciseJob(book!);
        if (!live) return;
        setJob(next);
        setError('');
        if (next?.saved !== job?.saved || next?.state === 'done') refreshRef.current();
      } catch {
        if (live) { setError('进度刷新失败'); timer = setTimeout(poll, 8000); }
      }
    }
    timer = setTimeout(poll, 3000);
    return () => { live = false; clearTimeout(timer); };
  }, [active, book, job]);

  const chapters = new Map(topics.map(t => [t.chapter_id, t.chapter]));
  const ids = new Set(plan.ids);
  const selected = topics.filter(t => plan.scope === 'book' || ids.has(plan.scope === 'chapter' ? t.chapter_id : t.id));
  const chapterCount = new Set(selected.map(t => t.chapter_id)).size;
  const total = plan.count * (plan.unit === 'total' ? 1 : plan.unit === 'chapter' ? chapterCount : selected.length);
  const custom = plan.exercise_types !== null;
  const valid = (!custom || !!plan.exercise_types?.length) && !!book && selected.length > 0 && total > 0 && total <= 2000 && plan.difficulty > 0
    && plan.count <= (plan.unit === 'total' ? 100 : 20);
  function change(fields: Partial<ExercisePlan>) {
    requestId.current = undefined;
    setPlan(prev => ({ ...prev, ...fields }));
    setError('');
  }

  async function submit(retry = false) {
    if (!book || sending || active || (!retry && !valid)) return;
    setSending(true);
    setError('');
    try {
      requestId.current ??= crypto.randomUUID();
      const next = retry && job ? await retryExercises(book, job.id)
        : await generateExercises(book, { ...plan, request_id: requestId.current, expected_total: total });
      requestId.current = undefined;
      setJob(next);
      setPlan(defaults);
      close();
    } catch (e) {
      setError(contentError(e, '未收到任务确认，请刷新进度后重试'));
    } finally {
      setSending(false);
    }
  }

  return <>
    {!open && job && <div style={{ marginBottom: 12 }}>
      <Space wrap>
        <Typography.Text strong>{books.find(b => b.id === book)?.title}</Typography.Text>
        <Typography.Text>{active ? '正在生成' : job.state === 'failed' ? '生成中断' : '已完成'} · 已入库 {job.saved} / {job.total} 题</Typography.Text>
        {typeOptions.map(({ value, label }) => job.type_counts?.[value]
          ? <Typography.Text type="secondary" key={value}>{label} {job.type_counts[value]}</Typography.Text>
          : null)}
        {job.saved > 0 && <Button type="link" onClick={() => filterBatch(job.id)}>查看本批题目</Button>}
        {job.state === 'failed' && <Button icon={<ReloadOutlined />} loading={sending}
          onClick={() => submit(true)}>继续生成剩余题目</Button>}
        {error && <Typography.Text type="danger">{error}</Typography.Text>}
      </Space>
      {active && <Progress percent={Math.floor(job.saved * 100 / job.total)} status="active" />}
    </div>}
    <Modal title="生成练习题" open={open} onCancel={close} onOk={() => submit()} width={600}
      confirmLoading={sending} closable={!sending} keyboard={!sending} maskClosable={false}
      cancelButtonProps={{ disabled: sending }} okButtonProps={{ disabled: !valid || active || loading }}
      okText={active ? '生成中' : valid ? `开始生成 ${total} 题` : '开始生成'}>
      <Form layout="vertical" disabled={sending}>
        <Form.Item label="教材" required>
          <Select showSearch optionFilterProp="label" placeholder="选择教材" value={book} disabled={loading || sending}
            onChange={id => { lastBook.current = id; setTopics([]); setBook(id); setJob(null); change(defaults); }}
            loading={loading} notFoundContent="暂无已解析教材"
            options={books.map(b => ({ value: b.id, label: b.title + ' · ' + gradeLabel(b.grade_range) }))} />
        </Form.Item>
        {error && <Alert type="error" message={error} action={<Button onClick={() => reload(n => n + 1)}>刷新</Button>} />}
        {job && (active || job.state === 'failed') && <Alert style={{ marginBottom: 16 }}
          type={active ? 'info' : 'warning'} message={`${active ? '正在生成' : '上次生成中断'} · 已入库 ${job.saved} / ${job.total} 题`}
          action={!active && <Button onClick={() => submit(true)}>继续剩余题目</Button>} />}
        <Form.Item label="出题范围">
          <Segmented block options={scopes} value={plan.scope}
            onChange={scope => change({ scope: scope as ExercisePlan['scope'], ids: [] })} />
        </Form.Item>
        {plan.scope !== 'book' && <Form.Item label={plan.scope === 'chapter' ? '章节' : '知识点'} required>
          <Select mode="multiple" showSearch allowClear listHeight={144} optionFilterProp="label" maxTagCount={3} loading={loading}
            placeholder={plan.scope === 'chapter' ? '搜索并选择一个或多个章节' : '按章节或知识点搜索，可多选'}
            value={plan.ids} onChange={values => change({ ids: values })}
            options={plan.scope === 'chapter' ? Array.from(chapters, ([value, label]) => ({ value, label }))
              : topics.map(t => ({ value: t.id, label: t.chapter + ' · ' + t.title }))} />
        </Form.Item>}
        <Row gutter={16}>
          <Col xs={24} sm={16}><Form.Item label="题型">
            <Segmented block options={modes} value={custom ? 'custom' : 'auto'}
              onChange={mode => change({ exercise_types: mode === 'auto' ? null : ['choice'] })} />
          </Form.Item></Col>
          <Col xs={24} sm={8}><Form.Item label="难度 (1-5)">
            <InputNumber min={1} max={5} precision={0} style={{ width: '100%' }} value={plan.difficulty || null}
              onChange={v => change({ difficulty: v ?? 0 })} />
          </Form.Item></Col>
        </Row>
        {custom && <Form.Item label="可选题型（多选）" required
          validateStatus={plan.exercise_types?.length ? undefined : 'error'}
          help={plan.exercise_types?.length ? undefined : '请至少选择一种题型'}>
          <Checkbox.Group<ExerciseType> options={typeOptions} value={plan.exercise_types ?? []}
            onChange={exercise_types => change({ exercise_types })} />
        </Form.Item>}
        <Row gutter={16}>
          <Col span={16}><Form.Item label="题量分配">
            <Select options={units} value={plan.unit} onChange={unit => change({ unit, count: 1 })} />
          </Form.Item></Col>
          <Col span={8}><Form.Item label="数量">
            <InputNumber min={1} max={plan.unit === 'total' ? 100 : 20} precision={0} style={{ width: '100%' }}
              value={plan.count || null} onChange={v => change({ count: v ?? 0 })} />
          </Form.Item></Col>
        </Row>
        <Typography.Paragraph type="secondary">视觉模型出题时会同时接收所选知识点对应的 PDF 参考页。</Typography.Paragraph>
        {book && !loading && !topics.length && !error ? <Alert type="warning" message="本教材还没有已入库的知识点" />
          : <Typography.Text type={total > 2000 ? 'danger' : 'secondary'}>
            范围：{chapterCount} 章 · {selected.length} 个知识点 · 共 {selected.length ? total : 0} 题
            {total > 2000 && '（单次最多 2000 题）'}
          </Typography.Text>}
      </Form>
    </Modal>
  </>;
}
