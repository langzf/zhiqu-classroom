import { useState, useEffect, useCallback } from 'react';
import { useNavigate } from 'react-router-dom';
import { Table, Button, Space, Typography, Tag, Upload, Modal, Form, Input, Select, Progress, Popconfirm, message } from 'antd';
import { DeleteOutlined, UploadOutlined, ReloadOutlined } from '@ant-design/icons';
import type { ColumnsType } from 'antd/es/table';
import { listTextbooks, deleteTextbook, contentError, uploadTextbook, triggerParse } from '@/api/content';
import type { Textbook } from '@zhiqu/shared';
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
  const [file, setFile] = useState<File>();
  const [uploadOpen, setUploadOpen] = useState(false);
  const [form] = Form.useForm();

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
    setFile(undefined);
    form.resetFields();
  }

  const handleUpload = async (values: { title: string; subject: string; grade_range: string }) => {
    if (!file) return message.warning('请先选择教材文件');
    setProgress(0);
    try {
      const data = new FormData();
      data.append('file', file);
      data.append('title', values.title.trim());
      data.append('subject', values.subject);
      data.append('grade_range', values.grade_range);
      await uploadTextbook(data, setProgress);
      message.success('上传成功，已排队解析');
      closeUpload();
      if (page === 1) await fetchData();
      else setPage(1);
    } catch (error) {
      message.error(contentError(error, '上传失败，请检查文件后重试'));
    } finally {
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
      render: (_: unknown, record: Textbook) => (
        <Space>
          <Button type="link" onClick={() => navigate(`/textbooks/${record.id}`)}>
            详情
          </Button>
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
        columns={columns}
        pagination={{
          current: page,
          pageSize: 10,
          total,
          onChange: setPage,
        }}
      />

      <Modal
        title="上传教材"
        open={uploadOpen}
        destroyOnClose
        closable={progress == null}
        maskClosable={false}
        keyboard={progress == null}
        onCancel={closeUpload}
        footer={null}
      >
        <Form form={form} layout="vertical" onFinish={handleUpload} disabled={progress != null}>
          <Form.Item label="教材文件" required>
            <Upload.Dragger accept=".pdf,.docx" maxCount={1} onRemove={() => setFile(undefined)}
              beforeUpload={selected => {
                if (!/\.(pdf|docx)$/i.test(selected.name) || !selected.size || selected.size > 50 * 1024 * 1024) {
                  message.error('请选择非空的 PDF 或 DOCX 文件，不超过 50 MB');
                  return Upload.LIST_IGNORE;
                }
                setFile(selected);
                form.setFieldValue('title', selected.name.replace(/\.[^.]+$/, '').slice(0, 200));
                const grade = GRADE_OPTIONS.find(g => selected.name.includes(g.label));
                const subject = subjectOptions.find(o => selected.name.includes(o.label));
                form.setFieldsValue({ grade_range: grade?.value, subject: subject?.value });
                return false;
              }}>
              <UploadOutlined style={{ fontSize: 26, color: '#1677ff' }} />
              <div>选择文件或拖放到这里</div>
              <Typography.Text type="secondary">PDF / DOCX · 最大 50 MB</Typography.Text>
            </Upload.Dragger>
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
          {progress != null && <Progress percent={progress} status="active" />}
          <Form.Item>
            <Button type="primary" htmlType="submit" loading={progress != null} block>上传</Button>
          </Form.Item>
        </Form>
      </Modal>
    </div>
  );
}
