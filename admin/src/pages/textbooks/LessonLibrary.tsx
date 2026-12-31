import { useCallback, useEffect, useRef, useState } from 'react';
import { Alert, Button, Checkbox, Drawer, Input, Modal, Popconfirm, Progress, Select, Space, Table, Tag, Typography, message } from 'antd';
import { PauseCircleOutlined, PlayCircleOutlined, ReloadOutlined, StopOutlined } from '@ant-design/icons';
import { catalog, control, start, type Catalog, type Point } from '@/api/lessons';
import { contentError } from '@/api/content';
import LessonEditor from './LessonEditor';

const labels: Record<string, string> = {
  missing: '未生成', stale: '待更新', review: '待审核', published: '已发布', withdrawn: '已撤回',
  pending: '排队中', running: '生成中', failed: '失败', skipped: '已跳过', paused: '已暂停',
  queued: '执行中', cancelled: '已取消', done: '已完成',
};

export default function LessonLibrary({ book, onClose }: { book: string; onClose: () => void }) {
  const [data, setData] = useState<Catalog>({ points: [], job: {} });
  const [loading, setLoading] = useState(true);
  const [sending, setSending] = useState(false);
  const [error, setError] = useState('');
  const [chapters, setChapters] = useState<string[]>([]);
  const [filter, setFilter] = useState<string>();
  const [search, setSearch] = useState('');
  const [selected, select] = useState<string[]>([]);
  const [editing, setEditing] = useState<Point>();
  const [regenerate, setRegenerate] = useState(false);
  const sequence = useRef(0);
  const requestId = useRef<{ key: string; id: string }>();
  const { job, points } = data;
  const running = job.state === 'queued' || job.state === 'running';
  const active = running || job.state === 'paused';
  const entries = Object.values(job.entries || {});
  const remaining = entries.filter(e => ['pending', 'running'].includes(e.state)).length;
  const failures = entries.filter(e => e.state === 'failed').length;

  const load = useCallback(async () => {
    const seq = ++sequence.current;
    try {
      const result = await catalog(book);
      if (seq === sequence.current) { setData(result); setError(''); }
    } catch (err) {
      if (seq === sequence.current) setError(contentError(err, '进度读取失败'));
    } finally { if (seq === sequence.current) setLoading(false); }
  }, [book]);
  useEffect(() => { void load(); return () => { sequence.current++; }; }, [load]);
  useEffect(() => {
    if (!running || sending) return;
    const timer = setInterval(load, 4000);
    return () => clearInterval(timer);
  }, [load, running, sending]);

  const state = (p: Point) => {
    const item = job.entries?.[p.id];
    if (item && ['running', 'pending'].includes(item.state)) return item.state;
    if (item && ['failed', 'review'].includes(item.state) && !p.manual) return item.state;
    return p.state;
  };
  const visible = points.filter(p => (!chapters.length || chapters.includes(p.chapter_id))
    && (!filter || state(p) === filter) && p.title.includes(search.trim()));
  const scope = selected.length ? visible.filter(p => selected.includes(p.id)) : visible;
  const candidates = scope.filter(p => !p.manual && (regenerate || ['missing', 'stale'].includes(p.state)));
  const chapterOptions = Array.from(new Map(points.map(p => [p.chapter_id, p.chapter])),
    ([value, label]) => ({ value, label }));

  async function perform(action: string) {
    if (sending) return;
    sequence.current++;
    setSending(true);
    try {
      if (action === 'start') {
        const ids = candidates.map(p => p.id);
        const key = JSON.stringify([ids, regenerate]);
        if (requestId.current?.key !== key) requestId.current = { key, id: crypto.randomUUID() };
        await start(book, ids, regenerate, requestId.current.id);
        requestId.current = undefined;
        select([]); setRegenerate(false);
      } else if (job.id) await control(book, job.id, action);
    } catch (err) { message.error(contentError(err, '任务操作失败')); }
    finally { await load(); setSending(false); }
  }

  function confirm() {
    Modal.confirm({ title: '生成并自动复核讲解？', okText: '开始生成', cancelText: '取消',
      content: <p>所选范围 {scope.length} 个，生成 {candidates.length} 个，跳过 {scope.length - candidates.length} 个。
        预计最多 {candidates.length * 2} 次模型调用（不含重试），其中 {candidates.filter(p => p.page).length} 个知识点会发送教材原页。
        通过后自动发布并准备默认语音。</p>, onOk: () => perform('start') });
  }

  return <Drawer open title="知识点讲解" width="min(1120px, 100%)" onClose={onClose}
    extra={<Button icon={<ReloadOutlined />} onClick={load}>刷新</Button>}>
    <Space direction="vertical" size="middle" style={{ width: '100%' }}>
      <Space wrap>
        <Typography.Text strong>已发布 {points.filter(p => p.visible).length} / {points.length}</Typography.Text>
        {job.state && <Tag>{labels[job.state]}</Tag>}
        {!!entries.length && <span>本次 {entries.length - remaining} / {entries.length} · 跳过 {job.skipped || 0} · 失败 {failures}</span>}
        {running && <Button disabled={sending} icon={<PauseCircleOutlined />} onClick={() => perform('pause')}>暂停</Button>}
        {job.state === 'paused' && <Button disabled={sending} icon={<PlayCircleOutlined />} onClick={() => perform('resume')}>继续</Button>}
        {active && <Popconfirm title="取消剩余讲解任务？" onConfirm={() => perform('cancel')}>
          <Button danger disabled={sending} icon={<StopOutlined />}>取消任务</Button></Popconfirm>}
        {job.state === 'done' && failures > 0 && <Button disabled={sending} onClick={() => perform('retry')}>重试失败项</Button>}
      </Space>
      {active && <Progress percent={Math.floor(100 * (entries.length - remaining) / Math.max(1, entries.length))} />}
      {error && <Alert type="error" message={error} />}
      <Space wrap>
        <Select mode="multiple" allowClear maxTagCount={1} placeholder="整本教材" style={{ width: 240 }}
          options={chapterOptions} value={chapters} onChange={v => { setChapters(v); select([]); }} />
        <Select allowClear value={filter} placeholder="全部状态" style={{ width: 128 }}
          options={Object.keys(labels).slice(0, 8).map(value => ({ value, label: labels[value] }))}
          onChange={v => { setFilter(v); select([]); }} />
        <Input.Search allowClear placeholder="知识点名称" value={search}
          onChange={e => { setSearch(e.target.value); select([]); }} style={{ width: 200 }} />
        <Checkbox checked={regenerate} disabled={active} onChange={e => setRegenerate(e.target.checked)}>重生成已有讲解</Checkbox>
        <Button type="primary" loading={sending} disabled={active || !candidates.length || !!error}
          onClick={confirm}>{regenerate ? '重新生成' : '补齐讲解'} ({candidates.length})</Button>
      </Space>
      <Table<Point> rowKey="id" size="small" loading={loading} dataSource={visible} scroll={{ x: 730 }}
        rowSelection={{ selectedRowKeys: selected, onChange: keys => select(keys.map(String)),
          getCheckboxProps: p => ({ disabled: p.manual || active }) }}
        pagination={{ defaultPageSize: 15, showSizeChanger: true, showTotal: total => '共 ' + total + ' 个' }}
        columns={[
          { title: '章节', dataIndex: 'chapter', width: '22%' },
          { title: '知识点', dataIndex: 'title', render: (title, p) => <>{title} {p.manual && <Tag>人工锁定</Tag>}</> },
          { title: '依据', width: 92, render: (_, p) => p.page ? '第 ' + p.page + ' 页' : '章节正文' },
          { title: '讲解状态', width: 170, render: (_, p) => <><Tag color={state(p) === 'published' ? 'green' :
            state(p) === 'failed' ? 'red' : 'default'}>{labels[state(p)]}</Tag>
            {!p.manual && <small>{job.entries?.[p.id]?.reason}</small>}</> },
          { title: '操作', width: 124, render: (_, p) => <Button type="link" onClick={() => setEditing(p)}>查看与订正</Button> },
        ]} />
    </Space>
    {editing && <LessonEditor point={editing} changed={load} onClose={() => setEditing(undefined)} />}
  </Drawer>;
}
