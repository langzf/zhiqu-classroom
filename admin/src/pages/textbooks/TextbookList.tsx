import { useState, useEffect, useCallback, useRef } from 'react';
import { useNavigate } from 'react-router-dom';
import { Alert, Table, Button, Space, Typography, Tag, Upload, Modal, Form, Input, Select, Progress, Popconfirm, message } from 'antd';
import { ExperimentOutlined, DeleteOutlined, UploadOutlined, ReloadOutlined, PauseOutlined } from '@ant-design/icons';
import type { ColumnsType } from 'antd/es/table';
import { ChapterSelection } from './KnowledgeBatch';
import { getTextbook, getReview, startReview, listTextbooks, deleteTextbook, contentError, uploadTextbook, triggerParse, TEXTBOOK_MAX_MIB, type Transfer } from '@/api/content';
import type { Textbook, Chapter } from '@zhiqu/shared';
import { SUBJECT_LABELS, PARSE_STATUS_LABELS, GRADE_OPTIONS, gradeLabel } from '@zhiqu/shared';
import type { Subject, ParseStatus } from '@zhiqu/shared';
import { formatDate } from '@zhiqu/shared';

const { Title } = Typography;

const parseStatusColor: Record<string, string> = {
  pending: 'default',
  parsing: 'processing',
  completed: 'success',
  failed: 'error',
};

export default function TextbookList() {
  const navigate = useNavigate();
  const [loading, setLoading] = useState(false);
  const [textbooks, setTextbooks] = useState<Textbook[]>([]);
  const [total, setTotal] = useState(0);
  const [page, setPage] = useState(1);
  const [progress, setProgress] = useState<number>();
  const [retrying, setRetrying] = useState(false);
  const [notice, setNotice] = useState('');
  const transfer = useRef<Transfer>();
  const active = useRef<AbortController>();
  const busy = progress != null;
  useEffect(() => () => active.current?.abort(), []);
  const [file, setFile] = useState<File>();
  const [uploadOpen, setUploadOpen] = useState(false);
  const [form] = Form.useForm();
  const [opening, setOpening] = useState<string>();
  const [batch, setBatch] = useState<{ id: string; title: string; chapters: Chapter[] }>();
  const [starting, setStarting] = useState(false);

  async function chooseChapters(book: Textbook) {
    if (opening) return;
    setOpening(book.id);
    try {
      const [detail, review] = await Promise.all([getTextbook(book.id), getReview(book.id)]);
      const chapters = detail.chapters.filter(c => review.entries[c.id]?.state === 'idle');
      if (['queued', 'running', 'paused'].includes(review.state) || !chapters.length) {
        if (!chapters.length && !['queued', 'running', 'paused'].includes(review.state)) {
          message.info('没有未处理的章节，已打开审核结果');
        }
        navigate('/textbooks/' + book.id);
        return;
      }
      setBatch({ id: book.id, title: book.title, chapters });
    } catch (error) {
      message.error(contentError(error, '无法读取章节和审核进度，请重试'));
    } finally {
      setOpening(undefined);
    }
  }

  async function submitBatch(keys: string[]) {
    if (!batch || starting || !keys.length) return;
    setStarting(true);
    try {
      const next = await startReview(batch.id, keys, false);
      if (['queued', 'running'].includes(next.state)) message.success('后台任务执行中');
      setBatch(undefined);
      navigate('/textbooks/' + batch.id);
    } catch (error) {
      message.error(contentError(error, '未收到任务确认，请在详情中查看进度'));
    } finally {
      setStarting(false);
    }
  }

  const fetchData = useCallback(async (quiet = false) => {
    if (!quiet) setLoading(true);
    try {
      const data = await listTextbooks({ page, page_size: 10 });
      setTextbooks(data.items);
      setTotal(data.total);
    } catch {
      message.error('加载教材列表失败');
    } finally {
      setLoading(false);
    }
  }, [page]);

  useEffect(() => {
    fetchData();
  }, [fetchData]);

  useEffect(() => {
    if (!textbooks.some(t => ['pending', 'parsing'].includes(t.parse_status))) return;
    const timer = setTimeout(() => void fetchData(true), 2500);
    return () => clearTimeout(timer);
  }, [textbooks, fetchData]);

  function closeUpload() {
    setUploadOpen(false);
    transfer.current = undefined;
    setNotice('');
    setFile(undefined);
    form.resetFields();
  }

  const handleUpload = async (values: { title: string; subject: string; grade_range: string }) => {
    if (!file) return message.warning('请先选择教材文件');
    if (active.current) return;
    const controller = new AbortController();
    active.current = controller;
    transfer.current ??= { id: crypto.randomUUID(), received: 0 };
    setNotice('');
    setRetrying(false);
    setProgress(Math.floor(transfer.current.received * 100 / file.size));
    try {
      await uploadTextbook(file, values, transfer.current, controller.signal, (percent, retry) => {
        setProgress(percent);
        setRetrying(retry);
      });
      message.success('上传成功，已排队解析');
      closeUpload();
      if (page === 1) void fetchData();
      else setPage(1);
    } catch (error) {
      if (controller.signal.aborted) {
        setNotice('已暂停，可继续上传');
      } else {
        setNotice(contentError(error, '未收到服务端确认，请继续上传'));
      }
    } finally {
      active.current = undefined;
      setProgress(undefined);
    }
  };

  const handleParse = async (id: string) => {
    try {
      await triggerParse(id);
      message.success('解析任务已提交');
      fetchData();
    } catch (error) {
      message.error(contentError(error, '触发解析失败'));
    }
  };

  const columns: ColumnsType<Textbook> = [
    { title: '教材名称', dataIndex: 'title', key: 'title' },
    {
      title: '科目',
      dataIndex: 'subject',
      key: 'subject',
      render: (v: Subject) => SUBJECT_LABELS[v] || v,
    },
    { title: '年级范围', dataIndex: 'grade_range', key: 'grade_range', render: gradeLabel },
    {
      title: '解析状态',
      dataIndex: 'parse_status',
      key: 'parse_status',
      render: (v: ParseStatus, row) => (
        <Space direction="vertical" size={0}>
          <Tag color={parseStatusColor[v]}>{PARSE_STATUS_LABELS[v] || v}</Tag>
          {row.parse_error && <Typography.Text type="danger">{row.parse_error}</Typography.Text>}
          {row.chapter_count != null && <span>{row.chapter_count} 章</span>}
        </Space>
      ),
    },
    {
      title: '创建时间',
      dataIndex: 'created_at',
      key: 'created_at',
      render: (v: string) => formatDate(v),
    },
    {
      title: '操作',
      key: 'actions',
      width: 278,
      render: (_: unknown, record: Textbook) => (
        <Space>
          <Button type="link" onClick={() => navigate(`/textbooks/${record.id}`)}>
            详情
          </Button>
          {record.parse_status === 'completed' && (
            <Button type="link" icon={<ExperimentOutlined />} loading={opening === record.id}
              disabled={!!opening && opening !== record.id} onClick={() => chooseChapters(record)}>
              批量提取并审核
            </Button>
          )}
          {record.parse_status === 'failed' && (
            <Button type="link" onClick={() => handleParse(record.id)}>
              重试
            </Button>
          )}
          {record.parse_status === 'failed' && (
            <Popconfirm title="移除此失败记录？" onConfirm={async () => {
              try { await deleteTextbook(record.id); await fetchData(); }
              catch { message.error('移除失败'); }
            }}>
              <Button type="text" danger icon={<DeleteOutlined />} title="移除失败记录" />
            </Popconfirm>
          )}
        </Space>
      ),
    },
  ];

  const subjectOptions = Object.entries(SUBJECT_LABELS).map(([k, v]) => ({
    value: k,
    label: v,
  }));

  return (
    <div>
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 16 }}>
        <Title level={4} style={{ margin: 0 }}>教材管理</Title>
        <Space>
          <Button icon={<ReloadOutlined />} title="刷新" onClick={() => fetchData()}>刷新</Button>
          <Button type="primary" icon={<UploadOutlined />} onClick={() => setUploadOpen(true)}>上传教材</Button>
        </Space>
      </div>

      <Table
        rowKey="id"
        loading={loading}
        dataSource={textbooks}
        scroll={{ x: 960 }}
        columns={columns}
        pagination={{
          current: page,
          pageSize: 10,
          total,
          onChange: setPage,
        }}
      />

      {batch && <ChapterSelection eligible={batch.chapters} title={batch.title} sending={starting}
        onClose={() => setBatch(undefined)} onStart={submitBatch} />}

      <Modal
        title="上传教材"
        open={uploadOpen}
        destroyOnClose
        closable={!busy}
        maskClosable={false}
        keyboard={!busy}
        onCancel={closeUpload}
        footer={null}
      >
        <Form form={form} layout="vertical" onFinish={handleUpload} disabled={busy}>
          <Form.Item label="教材文件" required>
            <Upload.Dragger accept=".pdf,.docx" maxCount={1} onRemove={() => {
              transfer.current = undefined;
              setNotice('');
              setFile(undefined);
            }}
              beforeUpload={selected => {
                if (!/\.(pdf|docx)$/i.test(selected.name) || !selected.size) {
                  message.error('请选择非空的 PDF 或 DOCX 文件');
                  return Upload.LIST_IGNORE;
                }
                if (selected.size > TEXTBOOK_MAX_MIB * 1024 * 1024) {
                  message.error(`教材超过 ${TEXTBOOK_MAX_MIB} MiB，请分册上传`);
                  return Upload.LIST_IGNORE;
                }
                transfer.current = undefined;
                setNotice('');
                setFile(selected);
                form.setFieldValue('title', selected.name.replace(/\.[^.]+$/, '').slice(0, 200));
                const grade = GRADE_OPTIONS.find(g => selected.name.includes(g.label));
                const subject = subjectOptions.find(o => selected.name.includes(o.label));
                form.setFieldsValue({ grade_range: grade?.value, subject: subject?.value });
                return false;
              }}>
              <UploadOutlined style={{ fontSize: 26, color: '#1677ff' }} />
              <div>选择文件或拖放到这里</div>
              <Typography.Text type="secondary">PDF / DOCX · 单本最大 {TEXTBOOK_MAX_MIB} MiB</Typography.Text>
            </Upload.Dragger>
            {file && <Typography.Text type="secondary">
              {file.size < 1024 * 1024 ? Math.ceil(file.size / 1024) + ' KiB' : (file.size / 1024 / 1024).toFixed(1) + ' MiB'}
            </Typography.Text>}
          </Form.Item>
          <Form.Item name="title" label="教材名称" rules={[{ required: true, whitespace: true }]}>
            <Input maxLength={200} />
          </Form.Item>
          <Form.Item name="subject" label="科目" rules={[{ required: true }]}>
            <Select options={subjectOptions} />
          </Form.Item>
          <Form.Item name="grade_range" label="年级" rules={[{ required: true }]}>
            <Select options={GRADE_OPTIONS} />
          </Form.Item>
          {notice && <Alert type="warning" showIcon message={notice} style={{ marginBottom: 16 }} />}
          {busy && <>
            <Typography.Text>{retrying ? '连接中断，正在重试' : '服务器已接收'}</Typography.Text>
            <Progress percent={progress} status="active" />
          </>}
          <Space.Compact block>
            <Button type="primary" htmlType="submit" loading={busy} block>
              {busy ? '上传中' : notice ? '继续上传' : '上传'}
            </Button>
            {busy && <Button disabled={false} icon={<PauseOutlined />} onClick={() => active.current?.abort()}>暂停</Button>}
          </Space.Compact>
        </Form>
      </Modal>
    </div>
  );
}
