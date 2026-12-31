import { useEffect, useState } from 'react';
import { Alert, Button, Collapse, Drawer, Form, Input, InputNumber, Modal, Popconfirm, Select, Space, Spin, Typography, message } from 'antd';
import { DeleteOutlined, PlusOutlined } from '@ant-design/icons';
import { history, update, type Details, type Lesson, type Point, type Version } from '@/api/lessons';
import { contentError } from '@/api/content';
import PageSource from './PageSource';
import { LessonBoard, type Board } from '@zhiqu/shared/lesson-board';

const blankStep = { title: '', text: '', speech: '' };
const required = [{ required: true, whitespace: true }];

export default function LessonEditor({ point, changed, onClose }: {
  point: Point; changed: () => Promise<void>; onClose: () => void;
}) {
  const [data, setData] = useState<Details>();
  const [version, setVersion] = useState<Version>();
  const [preview, setPreview] = useState<Lesson>();
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const [form] = Form.useForm();

  function show(item?: Version) {
    setVersion(item);
    form.resetFields();
    form.setFieldsValue({ ...(item?.lesson || { steps: [{ ...blankStep }, { ...blankStep }],
      quiz: { options: ['', ''], feedback: ['', ''], correct: 0 } }),
      evidence: item?.evidence || data?.tags?.evidence || '' });
  }

  useEffect(() => {
    let active = true;
    history(point.id).then(value => {
      if (!active) return;
      setData(value);
      show(value.versions[0]);
      if (!value.versions[0]?.evidence) form.setFieldValue('evidence', value.tags?.evidence || '');
    }).catch(err => { if (active) setError(contentError(err, '读取讲解失败')); });
    return () => { active = false; };
  }, [point.id]);

  async function submit(action: string) {
    if (!data || busy) return;
    const editing = action === 'save' || action === 'preview';
    const values = editing ? await form.validateFields().catch(() => null) : null;
    if (editing && !values) return;
    let lesson: Lesson | undefined;
    if (values) {
      const { goal, steps, quiz, summary } = values;
      lesson = { goal, steps: steps.map((s: Lesson['steps'][number], i: number) =>
        ({ ...s, board: s.board?.scene ? s.board : null, row: version?.lesson.steps[i]?.row })),
        quiz: { ...quiz, row: version?.lesson.quiz.row }, summary };
      for (const { board } of lesson.steps) {
        if (!board) continue;
        const keys = board.scene === 'campus' ? ['label', 'clue', 'anchor'] as const : ['label', 'clue'] as const;
        if (!board.cards || board.cards.length < 2 || keys.some(key =>
          new Set(board.cards.map(card => card[key]?.trim())).size !== board.cards.length)) {
          message.warning('每组至少两张卡片，标签、线索和指向位置不可重复');
          return;
        }
      }
    }
    if (action === 'preview') { setPreview(lesson); return; }
    setBusy(true);
    try {
      await update(point.id, action, data.versions, { version: version?.id, lesson, evidence: values?.evidence });
      message.success(action === 'withdraw' ? '讲解已撤回' : '讲解已发布');
      await changed();
      onClose();
    } catch (err) { message.error(contentError(err, '修改失败，请核对依据和自测答案')); }
    finally { setBusy(false); }
  }

  return <Drawer open forceRender title={point.title} width="min(780px, 100%)" onClose={onClose}
    extra={data && <Space wrap>
      <Button disabled={busy} onClick={() => submit('preview')}>预览</Button>
      {data.versions.some(v => v.state === 'published') &&
        <Popconfirm title="撤回当前已发布版本？" onConfirm={() => submit('withdraw')}>
          <Button danger disabled={busy}>撤回</Button>
        </Popconfirm>}
      {version && version.state !== 'published' && !version.stale &&
        <Popconfirm title="发布所选历史版本，忽略表单修改？" onConfirm={() => submit('publish')}>
          <Button disabled={busy}>发布此版</Button>
        </Popconfirm>}
      <Popconfirm title="确认内容、图示和答案无误？发布后锁定人工版本。" onConfirm={() => submit('save')}>
        <Button type="primary" loading={busy}>保存并发布</Button>
      </Popconfirm>
    </Space>}>
    {preview && <LessonPreview lesson={preview} close={() => setPreview(undefined)} />}
    {error ? <Alert type="error" message={error} /> : !data && <Spin />}
    {data && <>
      {!!version && <Select style={{ width: '100%', marginBottom: 12 }} value={version.id}
        options={data.versions.map((v, i) => ({ value: v.id,
          label: '第 ' + (data.versions.length - i) + ' 版 · ' + (v.stale ? '待更新' :
            v.state === 'published' ? '已发布' : v.state === 'draft' ? '待审核' : '历史') + ' · ' +
            (v.manual ? '人工' : v.model || '自动生成') + ' · ' + new Date(v.created_at).toLocaleString() }))}
        onChange={id => show(data.versions.find(v => v.id === id))} />}
      <PageSource chapterId={point.chapter_id} tags={data.tags} />
      <Collapse size="small" items={[{ key: 'text', label: point.chapter + ' · 教材正文',
        children: <div style={{ maxHeight: 260, overflow: 'auto', whiteSpace: 'pre-wrap' }}>{data.source || '无正文'}</div> }]} />
    </>}
    <Form form={form} layout="vertical" style={{ marginTop: 16, display: data ? 'block' : 'none' }}>
      <Form.Item name="evidence" label="教材依据（原文摘句或已核验图示依据）" rules={required}><Input.TextArea maxLength={360} /></Form.Item>
      <Form.Item name="goal" label="学习目标" rules={required}><Input maxLength={360} /></Form.Item>
      <Form.List name="steps">{(fields, ops) => <>
        {fields.map(({ key, name }) => <section key={key}>
          <Space><Typography.Title level={5}>第 {name + 1} 步</Typography.Title>
            {fields.length > 2 && !version?.lesson.steps.some(s => s.row || s.board) && <Button aria-label="移除步骤" type="text"
              icon={<DeleteOutlined />} onClick={() => ops.remove(name)} />}</Space>
          <Form.Item name={[name, 'title']} label="标题" rules={required}><Input maxLength={32} /></Form.Item>
          <Form.Item name={[name, 'text']} label="讲解" rules={required}><Input.TextArea autoSize maxLength={360} /></Form.Item>
          <Form.Item name={[name, 'speech']} label="朗读稿" rules={required}><Input.TextArea autoSize maxLength={360} /></Form.Item>
          <BoardFields index={name} />
          <Diagram row={version?.lesson.steps[name]?.row} />
        </section>)}
        {fields.length < 5 && <Button icon={<PlusOutlined />} onClick={() => ops.add({ ...blankStep })}>增加步骤</Button>}
      </>}</Form.List>
      <Typography.Title level={5}>随堂自测</Typography.Title>
      <Diagram row={version?.lesson.quiz.row} />
      <Form.Item name={['quiz', 'question']} label="问题" rules={required}><Input maxLength={360} /></Form.Item>
      {(version?.lesson.quiz.options || ['', '']).map((_, i) => <div key={i} style={{ display: 'flex', gap: 8 }}>
        <Form.Item name={['quiz', 'options', i]} label={'选项 ' + (i + 1)} rules={required}><Input maxLength={360} /></Form.Item>
        <Form.Item name={['quiz', 'feedback', i]} label="作答反馈" rules={required} style={{ flex: 1 }}><Input maxLength={360} /></Form.Item>
      </div>)}
      <Form.Item name={['quiz', 'correct']} label="正确选项" rules={[{ required: true }]}>
        <Select options={(version?.lesson.quiz.options || ['', '']).map((_, i) => ({ value: i, label: '选项 ' + (i + 1) }))} />
      </Form.Item>
      <Form.Item name="summary" label="总结" rules={required}><Input.TextArea maxLength={360} /></Form.Item>
    </Form>
  </Drawer>;
}

function BoardFields({ index }: { index: number }) {
  const form = Form.useFormInstance();
  const path = ['steps', index, 'board'];
  const scene: Board['scene'] | undefined = Form.useWatch([...path, 'scene'], form);
  return <>
    <Form.Item name={[index, 'board', 'scene']} label="互动演示与配对游戏">
      <Select placeholder="无演示" allowClear options={[
        { value: 'campus', label: '校园看图指认' }, { value: 'counters', label: '计数演示' },
        { value: 'cards', label: '概念配对' },
      ]} onChange={value => {
        const cards = form.getFieldValue([...path, 'cards']) || [{}, {}];
        form.setFieldValue([...path, 'cards'], value ? cards.map(({ label, caption, clue }: Board['cards'][number]) =>
          ({ label, caption, clue })) : undefined);
      }} />
    </Form.Item>
    {scene && <Form.List name={[index, 'board', 'cards']}>{(fields, ops) => <>
      {fields.map(({ name, key }) => <Space key={key} wrap align="start">
        <Form.Item name={[name, 'label']} label="标签" rules={required}><Input style={{ width: 90 }} maxLength={scene === 'campus' ? 3 : 12} /></Form.Item>
        <Form.Item name={[name, 'caption']} label="讲解" rules={required}><Input maxLength={32} /></Form.Item>
        <Form.Item name={[name, 'clue']} label="游戏线索" rules={required}><Input maxLength={56} /></Form.Item>
        {scene === 'campus' && <Form.Item name={[name, 'anchor']} label="指向" rules={required}>
          <Select style={{ width: 114 }} options={Object.entries({
            sky: '蓝天', grass: '草地', left: '黄衣女孩', center: '蓝衣男孩', right: '抱球男孩',
          }).map(([value, label]) => ({ value, label }))} />
        </Form.Item>}
        {scene === 'counters' && <Form.Item name={[name, 'count']} label="圆点数量" rules={[{ required: true }]}>
          <InputNumber min={1} max={10} precision={0} />
        </Form.Item>}
        {fields.length > 2 && <Button aria-label="移除卡片" icon={<DeleteOutlined />} onClick={() => ops.remove(name)} />}
      </Space>)}
      {fields.length < 4 && <Button icon={<PlusOutlined />} onClick={() => ops.add({})}>增加卡片</Button>}
    </>}</Form.List>}
  </>;
}

function Diagram({ row }: { row: Lesson['quiz']['row'] | undefined }) {
  if (!row) return null;
  return <p>{row.direction === 'left' ? '从左数' : '从右数'}：
    {Array.from({ length: row.count }, (_, i) => i + 1 === row.marked ? '★' : '○').join(' ')}</p>;
}

function LessonPreview({ lesson, close }: { lesson: Lesson; close: () => void }) {
  const [selected, choose] = useState<number>();
  return <Modal title="学生预览" open onCancel={close} footer={null} width={440}>
    <p>{lesson.goal}</p>
    {lesson.steps.map((step, i) => <section key={i}>
      <Typography.Title level={5}>{i + 1}. {step.title}</Typography.Title>
      {step.board && <LessonBoard board={step.board} />}
      <Diagram row={step.row} />
      <p>{step.text}</p>
    </section>)}
    <Typography.Title level={5}>随堂自测</Typography.Title>
    <Diagram row={lesson.quiz.row} />
    <p>{lesson.quiz.question}</p>
    <Space wrap>{lesson.quiz.options.map((option, i) => <Button key={i} onClick={() => choose(i)}
      type={selected === i ? 'primary' : 'default'}>{option}</Button>)}</Space>
    {selected !== undefined && <p role="status">{selected === lesson.quiz.correct ? '答对了！' : '再想想：'}
      {lesson.quiz.feedback[selected]}</p>}
    <Typography.Title level={5}>记一记</Typography.Title>
    <p>{lesson.summary}</p>
  </Modal>;
}
