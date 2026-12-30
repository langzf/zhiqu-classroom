import { useCallback, useEffect, useRef, useState } from 'react';
import { Alert, Button, Checkbox, Modal, Popconfirm, Progress, Space, Typography, message } from 'antd';
import { ExperimentOutlined, PauseCircleOutlined, PlayCircleOutlined, ReloadOutlined, StopOutlined } from '@ant-design/icons';
import type { Chapter } from '@zhiqu/shared';
import { contentError, controlReview, type ReviewAction, getReview, startReview, type KnowledgeReview } from '@/api/content';

export const chapterLabels = {
  idle: '', pending: '排队中', running: '审核中', approved: '已入库',
  skipped: '非教学页', empty: '无知识点', manual: '需人工处理', existing: '已有知识点', failed: '失败',
};

interface Props {
  id: string;
  chapters: Chapter[];
  review: KnowledgeReview | null;
  setReview: (value: KnowledgeReview) => void;
  unsaved: string | null;
  revision: number;
}

export default function KnowledgeBatch({ id, chapters, review, setReview, unsaved, revision }: Props) {
  const [choosing, setChoosing] = useState(false);
  const [sending, setSending] = useState(false);
  const [failed, setFailed] = useState(false);
  const busy = review?.state === 'queued' || review?.state === 'running';
  const sequence = useRef(0);
  const load = useCallback(async () => {
    const request = ++sequence.current;
    try {
      const next = await getReview(id);
      if (request !== sequence.current) return;
      setReview(next);
      setFailed(false);
    } catch {
      if (request === sequence.current) setFailed(true);
    }
  }, [id, setReview]);

  useEffect(() => { void load(); return () => { sequence.current++; }; }, [load, revision]);
  useEffect(() => {
    if (!busy || sending) return;
    const timer = setTimeout(() => void load(), failed ? 8000 : 3000);
    return () => clearTimeout(timer);
  }, [busy, review, load, failed, sending]);

  if (failed) return <Alert type="warning" message="未能刷新任务进度"
    action={<Button onClick={load}>重试</Button>} />;
  if (!review) return <Progress percent={0} showInfo={false} />;

  const entries = Object.values(review.entries);
  const eligible = chapters.filter(c => review.entries[c.id]?.state === 'idle' && c.id !== unsaved);
  const retry = chapters.filter(c => ['failed', 'pending'].includes(review.entries[c.id]?.state) && c.id !== unsaved);
  const total = entries.filter(e => !['idle', 'existing'].includes(e.state)).length;
  const done = entries.filter(e => ['approved', 'skipped', 'empty', 'manual', 'failed'].includes(e.state)).length;
  const count = entries.reduce((n, e) => n + (e.count ?? 0), 0);
  const manual = entries.filter(e => e.state === 'manual').length;
  const skipped = entries.filter(e => e.state === 'skipped').length;
  const empty = entries.filter(e => e.state === 'empty').length;
  const failures = entries.filter(e => e.state === 'failed');
  const reasons = [...new Set(failures.map(e => e.reason).filter(Boolean))];
  const existing = entries.filter(e => e.state === 'existing').length;
  const paused = review.state === 'paused';

  const manualPause = review.pause_reason === 'manual';
  const jobId = review.job_id;

  async function control(action: ReviewAction) {
    if (sending) return;
    setSending(true);
    const request = ++sequence.current;
    try {
      const next = await controlReview(id, action, jobId);
      if (request === sequence.current) setReview(next);
    } catch (error) {
      message.error(contentError(error, '操作失败，请刷新任务进度'));
      await load();
    } finally {
      setSending(false);
    }
  }

  async function run(keys: string[], retryOnly: boolean) {
    if (sending || !keys.length) return;
    setSending(true);
    try {
      const request = ++sequence.current;
      const next = await startReview(id, keys, retryOnly);
      if (request !== sequence.current) return;
      setReview(next);
      setChoosing(false);
      message.info(['queued', 'running'].includes(next.state) ? '后台任务执行中' : '没有需要新增的知识点');
    } catch (error) {
      message.error(contentError(error, '无法启动任务，请刷新后查看进度'));
    } finally {
      setSending(false);
    }
  }

  return <div style={{ marginTop: 20 }}>
    <Space wrap>
      <Typography.Text strong>知识点提取与审核</Typography.Text>
      {total > 0 && <Typography.Text>{done} / {total} 章 · 自动入库 {count} 条</Typography.Text>}
      {!!existing && <Typography.Text type="secondary">已有知识点 {existing} 章</Typography.Text>}
      {!!manual && <Typography.Text type="warning">需人工处理 {manual} 章</Typography.Text>}
      {!!skipped && <Typography.Text type="secondary">已跳过 {skipped} 个非教学页</Typography.Text>}
      {!!empty && <Typography.Text type="secondary">无知识点 {empty} 章</Typography.Text>}
      {!!failures.length && <Typography.Text type="danger">失败 {failures.length} 章</Typography.Text>}
      {review.state === 'cancelled' && <Typography.Text type="secondary">任务已取消</Typography.Text>}
      {busy && <Button icon={<PauseCircleOutlined />} disabled={sending}
        onClick={() => control('pause')}>暂停</Button>}
      {paused && <Button type="primary" icon={<PlayCircleOutlined />} disabled={sending || !!unsaved}
        onClick={() => control('resume')}>继续</Button>}
      {(busy || paused) && <Popconfirm title="取消本次提取与审核？" description="已入库的知识点会保留，未完成的章节可重新选择。"
        okText="取消任务" cancelText="返回" onConfirm={() => control('cancel')}>
        <Button danger icon={<StopOutlined />} disabled={sending}>取消任务</Button>
      </Popconfirm>}
      {!busy && !paused && !!eligible.length && <Button type="primary" icon={<ExperimentOutlined />}
        disabled={sending} onClick={() => setChoosing(true)}>批量提取并审核</Button>}
      {!busy && !paused && !!retry.length && <Button icon={<ReloadOutlined />} loading={sending}
        onClick={() => run(retry.map(c => c.id), true)}>重试未完成章节</Button>}
    </Space>
    {!busy && !paused && !!retry.length && <Typography.Paragraph type="secondary">重试将重新发送未完成章节，视觉模型会接收 PDF 原页。</Typography.Paragraph>}
    {(busy || paused) && <Progress percent={Math.floor(done * 100 / Math.max(1, total))} status={busy ? 'active' : 'normal'} />}
    {(paused || (!busy && reasons.length > 0)) && <Alert type="warning" showIcon
      message={paused ? (manualPause ? '任务已手动暂停' : '连续三章处理失败，任务已自动暂停') : '部分章节处理失败'}
      description={[...reasons, paused && (manualPause ? '继续时从未完成的章节开始，已入库内容不重复处理。'
        : '继续时将重试失败和排队的章节。'), paused && unsaved && '请先处理未保存的候选。'].filter(Boolean).join('；')} />}
    {choosing && <ChapterSelection eligible={eligible} unsaved={!!unsaved}
      sending={sending} onClose={() => setChoosing(false)} onStart={keys => run(keys, false)} />}
  </div>;
}

interface SelectionProps {
  eligible: Chapter[];
  unsaved?: boolean;
  title?: string;
  sending: boolean;
  onClose: () => void;
  onStart: (keys: string[]) => void;
}

export function ChapterSelection({ eligible, unsaved, title, sending, onClose, onStart }: SelectionProps) {
  const [selected, setSelected] = useState(() => eligible.map(c => c.id));
  const selection = eligible.filter(c => selected.includes(c.id)).map(c => c.id);
  return (
    <Modal title={title ? '批量提取并审核 · ' + title : '批量提取并审核'} open confirmLoading={sending}
      onCancel={() => !sending && onClose()} onOk={() => onStart(selection)}
      okText={`开始处理 ${selection.length} 章`} okButtonProps={{ disabled: !selection.length }}>
      <p>所选章节将发送给提取模型。视觉模型会同时接收 PDF 原页，逐组提取和复核。通过后直接入库，学生可见。</p>
      <p>已排除有知识点的章节{unsaved ? '和当前有未保存候选的章节' : ''}。每章按每组最多 6 页处理，每组最多调用 2 次，不含重试。</p>
      <Checkbox checked={selection.length === eligible.length} indeterminate={!!selection.length && selection.length < eligible.length}
        onChange={e => setSelected(e.target.checked ? eligible.map(c => c.id) : [])}>全选可处理章节（{eligible.length}）</Checkbox>
      <div style={{ maxHeight: 320, overflowY: 'auto', marginTop: 12, display: 'grid', gap: 8 }}>
        {eligible.map(c => <Checkbox key={c.id} checked={selection.includes(c.id)}
          onChange={e => setSelected(e.target.checked ? [...selection, c.id] : selection.filter(k => k !== c.id))}>
          {c.title}
        </Checkbox>)}
      </div>
    </Modal>
  );
}
