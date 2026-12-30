import { useState, useEffect, useCallback } from 'react';
import { useParams, useNavigate } from 'react-router-dom';
import { Descriptions, Button, Spin, Tree, Typography, Tag, Card, Space, Empty, Collapse, message, Modal, Form, Input, InputNumber, Popconfirm, Tooltip } from 'antd';
import { ArrowLeftOutlined, ReloadOutlined, PlusOutlined, ExperimentOutlined } from '@ant-design/icons';
import KnowledgeBatch, { chapterLabels } from './KnowledgeBatch';
import { chapterPage, type KnowledgeReview, updateKnowledgePoint, getTextbook, listKnowledgePoints, triggerParse, suggestPoints, createKnowledgePoint, contentError, type PointDraft } from '@/api/content';
import type { Textbook, Chapter, KnowledgePoint } from '@zhiqu/shared';
import { SUBJECT_LABELS, PARSE_STATUS_LABELS, formatDate, gradeLabel } from '@zhiqu/shared';
import type { Subject, ParseStatus } from '@zhiqu/shared';
import type { DataNode } from 'antd/es/tree';

const { Text } = Typography;

const parseStatusColor: Record<string, string> = {
  pending: 'default',
  parsing: 'processing',
  completed: 'success',
  failed: 'error',
};

function chaptersToTree(chapters: Chapter[], review: KnowledgeReview | null): DataNode[] {
  const map = new Map<string, DataNode & { children: DataNode[] }>();
  const roots: DataNode[] = [];

  for (const ch of chapters) {
    const status = review?.entries[ch.id]?.state ?? 'idle';
    const label = review?.state === 'paused' && status === 'pending' ? '待继续' : chapterLabels[status];
    const color = { idle: '', running: 'processing', pending: 'default', manual: 'warning', skipped: 'default', empty: 'default',
      existing: 'default', approved: 'success', failed: 'error' }[status];
    map.set(ch.id, { key: ch.id, title: <Space wrap size={4}><span>{ch.title}</span>
      {label && <Tag color={color} title={review?.entries[ch.id]?.reason}>{label}</Tag>}</Space>, children: [] });
  }
  for (const ch of chapters) {
    const node = map.get(ch.id)!;
    if (ch.parent_id && map.has(ch.parent_id)) {
      map.get(ch.parent_id)!.children.push(node);
    } else {
      roots.push(node);
    }
  }
  return roots;
}

function PageSource({ chapterId, tags }: { chapterId: string; tags?: KnowledgePoint['tags'] }) {
  const page = tags?.source_page;
  const [open, setOpen] = useState(false);
  const [url, setUrl] = useState('');
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    if (!open || typeof page !== 'number') return;
    const controller = new AbortController();
    let objectUrl = '';
    setFailed(false);
    setUrl('');
    chapterPage(chapterId, page, controller.signal).then(blob => {
      if (!controller.signal.aborted) {
        objectUrl = URL.createObjectURL(blob);
        setUrl(objectUrl);
      }
    }).catch(() => { if (!controller.signal.aborted) setFailed(true); });
    return () => {
      controller.abort();
      if (objectUrl) URL.revokeObjectURL(objectUrl);
    };
  }, [chapterId, open, page]);
  if (typeof page !== 'number') return null;
  return <>
    <Button type="link" size="small" onClick={() => setOpen(true)}>查看原页 · PDF 第 {page} 页</Button>
    <Modal open={open} title={`教材原页 · PDF 第 ${page} 页`} width={840} footer={null}
      onCancel={() => setOpen(false)} destroyOnClose>
      {typeof tags?.evidence === 'string' && <p style={{ marginBottom: 12 }}>
        {tags.evidence_type === 'visual' ? '图示依据' : '原文依据'}：{tags.evidence}
      </p>}
      {failed ? <Empty description="原页加载失败，请检查 PDF 原件" /> : url
        ? <img style={{ width: '100%', display: 'block' }} src={url} alt={`教材第 ${page} 页`} /> : <Spin />}
    </Modal>
  </>;
}

export default function TextbookDetail() {
  const { id } = useParams<{ id: string }>();
  const navigate = useNavigate();
  const [loading, setLoading] = useState(true);
  const [textbook, setTextbook] = useState<Textbook | null>(null);
  const [chapters, setChapters] = useState<Chapter[]>([]);
  const [selectedChapter, setSelectedChapter] = useState<string | null>(null);
  const [knowledgePoints, setKnowledgePoints] = useState<KnowledgePoint[]>([]);
  const [kpLoading, setKpLoading] = useState(false);

  const [drafts, setDrafts] = useState<PointDraft[]>([]);
  const [extracting, setExtracting] = useState(false);
  const [saving, setSaving] = useState(false);
  const [editing, setEditing] = useState<number | string>();
  const [review, setReview] = useState<KnowledgeReview | null>(null);
  const [revision, setRevision] = useState(0);
  const chapterStatus = selectedChapter ? review?.entries[selectedChapter]?.state : undefined;
  const [form] = Form.useForm<PointDraft>();

  const fetchDetail = useCallback(async (quiet = false) => {
    if (!id) return;
    if (!quiet) setLoading(true);
    try {
      const tb = await getTextbook(id);
      setTextbook(tb);
      setChapters(tb.chapters);
    } catch {
      message.error('加载教材详情失败');
    } finally {
      setLoading(false);
    }
  }, [id]);

  useEffect(() => {
    fetchDetail();
  }, [fetchDetail]);

  useEffect(() => {
    if (!textbook || !['pending', 'parsing'].includes(textbook.parse_status)) return;
    const timer = setTimeout(() => void fetchDetail(true), 2500);
    return () => clearTimeout(timer);
  }, [textbook, fetchDetail]);

  useEffect(() => {
    if (!selectedChapter) return;
    let live = true;
    setKnowledgePoints([]);
    setKpLoading(true);
    listKnowledgePoints(selectedChapter)
      .then(rows => { if (live) setKnowledgePoints(rows); })
      .catch(() => { if (live) message.error('加载知识点失败'); })
      .finally(() => { if (live) setKpLoading(false); });
    return () => { live = false; };
  }, [selectedChapter, chapterStatus]);

  async function extract() {
    if (!selectedChapter) return;
    setExtracting(true);
    try {
      const points = await suggestPoints(selectedChapter);
      setDrafts(points);
      if (!points.length) message.info('本章未提取到可用知识点，可手动添加');
    } catch (error) {
      message.error(contentError(error, '提取失败，请稍后重试'));
    } finally {
      setExtracting(false);
    }
  }

  function correct(point: KnowledgePoint) {
    setEditing(point.id);
    form.setFieldsValue({ title: point.title, description: point.description, difficulty: point.difficulty });
  }

  function edit(index: number) {
    setEditing(index);
    const { title, description, difficulty } = drafts[index] ?? { title: '', description: '', difficulty: 3 };
    form.setFieldsValue({ title, description, difficulty });
  }

  async function save(values: PointDraft) {
    if (!selectedChapter || saving) return;
    setSaving(true);
    try {
      const point = typeof editing === 'string'
        ? await updateKnowledgePoint(editing, values)
        : await createKnowledgePoint(selectedChapter, { ...values, tags: drafts[editing ?? -1]?.tags });
      setKnowledgePoints(rows => typeof editing === 'string'
        ? rows.map(row => row.id === point.id ? point : row) : [...rows, point]);
      setRevision(n => n + 1);
      setDrafts(rows => rows.filter((_, index) => index !== editing));
      setEditing(undefined);
      message.success(typeof editing === 'string' ? '订正已保存' : '知识点已确认，可用于练习');
    } catch (error) {
      message.error(contentError(error, '保存失败'));
    } finally {
      setSaving(false);
    }
  }

  const handleParse = async (rebuild = false) => {
    if (!id) return;
    try {
      const pending = await triggerParse(id, rebuild);
      setTextbook(pending);
      setReview(null);
      setSelectedChapter(null);
      setKnowledgePoints([]);
      setKpLoading(false);
      message.success('解析任务已提交');
      await fetchDetail(true);
    } catch (error) {
      message.error(contentError(error, '触发解析失败'));
    }
  };

  if (loading) return <Spin size="large" style={{ display: 'block', margin: '100px auto' }} />;
  if (!textbook) return <Empty description="教材不存在" />;

  const rebuildBlocker = !review ? '正在读取任务状态'
    : ['queued', 'running', 'paused'].includes(review.state) ? '请先完成或取消提取任务'
    : Object.values(review.entries).some(e => ['approved', 'existing'].includes(e.state)) ? '已有知识点，不能覆盖目录'
    : drafts.length || extracting || saving ? '请先处理当前章节的候选' : '';
  const treeData = chaptersToTree(chapters, review);
  const selectedChapterObj = chapters.find((c) => c.id === selectedChapter);

  return (
    <div>
      <Space style={{ marginBottom: 16 }}>
        <Button icon={<ArrowLeftOutlined />} onClick={() => navigate('/textbooks')}>
          返回
        </Button>
        <Button icon={<ReloadOutlined />} onClick={() => fetchDetail()}>刷新</Button>
        {textbook.parse_status === 'failed' && (
          <Button type="primary" onClick={() => handleParse()}>重新解析</Button>
        )}
        {textbook.parse_status === 'completed' && (
          <Tooltip title={rebuildBlocker}>
            <span><Popconfirm title="使用原文件重新解析目录？" description="成功后将替换章节和旧任务进度，不会自动提取知识点。"
              disabled={!!rebuildBlocker} okText="重新解析" cancelText="取消" onConfirm={() => handleParse(true)}>
              <Button disabled={!!rebuildBlocker}>重新解析</Button>
            </Popconfirm></span>
          </Tooltip>
        )}
      </Space>

      <Descriptions title={textbook.title} bordered column={2}>
        <Descriptions.Item label="科目">
          {SUBJECT_LABELS[textbook.subject as Subject] || textbook.subject}
        </Descriptions.Item>
        <Descriptions.Item label="年级范围">{gradeLabel(textbook.grade_range)}</Descriptions.Item>
        <Descriptions.Item label="解析状态">
          <Tag color={parseStatusColor[textbook.parse_status]}>
            {PARSE_STATUS_LABELS[textbook.parse_status as ParseStatus] || textbook.parse_status}
          </Tag>
          {textbook.parse_error && <Text type="danger">{textbook.parse_error}</Text>}
          {textbook.page_count && <Text>{textbook.page_count} 页 · </Text>}
          {textbook.chapter_count != null && <Text>{textbook.chapter_count} 章</Text>}
        </Descriptions.Item>
        <Descriptions.Item label="创建时间">{formatDate(textbook.created_at)}</Descriptions.Item>
      </Descriptions>
      {textbook.parse_status === 'completed' && id && <KnowledgeBatch id={id} chapters={chapters}
        review={review} setReview={setReview} revision={revision}
        unsaved={drafts.length || extracting ? selectedChapter : null} />}

      <div style={{ display: 'flex', gap: 24, marginTop: 24 }}>
        {/* Chapter Tree */}
        <Card title="章节目录" style={{ width: 300, flexShrink: 0 }}>
          {treeData.length > 0 ? (
            <Tree
              treeData={treeData}
              disabled={extracting || textbook.parse_status !== 'completed'}
              defaultExpandAll
              onSelect={(keys) => {
                if (keys.length > 0 && keys[0] !== selectedChapter) {
                  setSelectedChapter(keys[0] as string);
                  setDrafts([]);
                }
              }}
              selectedKeys={selectedChapter ? [selectedChapter] : []}
            />
          ) : (
            <Empty description="暂无章节" image={Empty.PRESENTED_IMAGE_SIMPLE} />
          )}
        </Card>

        {/* Knowledge Points */}
        <Card
          title={selectedChapterObj ? `${selectedChapterObj.title} - 知识点` : '知识点'}
          style={{ flex: 1 }}
        >
          {selectedChapter && textbook.parse_status === 'completed' && !kpLoading && (
            <Space wrap style={{ marginBottom: 16 }}>
              <Button icon={<PlusOutlined />} onClick={() => edit(-1)}>添加知识点</Button>
              <Popconfirm title="发送本章内容给提取模型？视觉模型将同时接收 PDF 原页。" onConfirm={extract}>
                <Button icon={<ExperimentOutlined />} loading={extracting} disabled={chapterStatus === 'running' || chapterStatus === 'pending'}>提取候选</Button>
              </Popconfirm>
            </Space>
          )}
          {drafts.map((draft, index) => (
            <div key={index} style={{ marginBottom: 8 }}>
              <Tag>待确认</Tag>{draft.title}
              {selectedChapter && <PageSource chapterId={selectedChapter} tags={draft.tags} />}
              <Button type="link" onClick={() => edit(index)}>审核</Button>
              <Button type="text" onClick={() => setDrafts(rows => rows.filter((_, i) => i !== index))}>忽略</Button>
            </div>
          ))}
          <Modal forceRender title={typeof editing === 'string' ? '订正知识点' : '确认知识点'} open={editing !== undefined} okText="确认保存"
            confirmLoading={saving} onOk={() => form.submit()} onCancel={() => !saving && setEditing(undefined)}>
            <Form form={form} layout="vertical" onFinish={save}>
              <Form.Item name="title" label="知识点名称" rules={[{ required: true, whitespace: true }]}>
                <Input maxLength={200} />
              </Form.Item>
              <Form.Item name="description" label="说明"><Input.TextArea rows={4} /></Form.Item>
              <Form.Item name="difficulty" label="难度" rules={[{ required: true }]}>
                <InputNumber min={1} max={5} precision={0} />
              </Form.Item>
            </Form>
          </Modal>
          {kpLoading ? (
            <Spin />
          ) : knowledgePoints.length > 0 ? (
            <Collapse
              items={knowledgePoints.map((kp) => ({
                key: kp.id,
                label: (
                  <Space>
                    <Text strong>{kp.title}</Text>
                    <Tag color="blue">难度 {kp.difficulty}</Tag>
                    {kp.bloom_level && <Tag color="orange">{kp.bloom_level}</Tag>}
                  </Space>
                ),
                extra: <Button type="link" size="small" onClick={e => {
                  e.stopPropagation();
                  correct(kp);
                }}>订正</Button>,
                children: (
                  <div>
                    <Text>{kp.description || '暂无描述'}</Text>
                    <PageSource chapterId={kp.chapter_id} tags={kp.tags} />
                    {kp.tags && Object.keys(kp.tags).length > 0 && (
                      <div style={{ marginTop: 8 }}>
                        {Object.entries(kp.tags).filter(([k]) => !['source_page', 'evidence', 'evidence_type'].includes(k)).map(([k, v]) => (
                          <Tag key={k}>{`${k}: ${v}`}</Tag>
                        ))}
                      </div>
                    )}
                  </div>
                ),
              }))}
            />
          ) : (
            <Empty
              description={selectedChapter ? '该章节暂无知识点' : '请选择章节查看知识点'}
              image={Empty.PRESENTED_IMAGE_SIMPLE}
            />
          )}
        </Card>
      </div>
    </div>
  );
}
