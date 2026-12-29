import { useEffect, useState, useCallback } from 'react';
import {
  Table, Tag, Select, Space, Card, Typography, Button, Modal,
} from 'antd';
import { EyeOutlined, ReloadOutlined, ThunderboltOutlined } from '@ant-design/icons';
import type { ColumnsType } from 'antd/es/table';
import type { GeneratedResource } from '@zhiqu/shared';
import { listExercises } from '@/api/content';
import GenerateExercises from './GenerateExercises';
import ChoiceReview from './ChoiceReview';
import { EXERCISE_TYPE_LABELS } from '@zhiqu/shared';

const { Title } = Typography;
const typeLabels = { ...EXERCISE_TYPE_LABELS, choice: '单选题' };

export default function ExerciseList() {
  const [data, setData] = useState<GeneratedResource[]>([]);
  const [loading, setLoading] = useState(false);
  const [review, setReview] = useState<GeneratedResource | 'manual'>();
  const [page, setPage] = useState(1);
  const [total, setTotal] = useState(0);
  const [typeFilter, setTypeFilter] = useState<string | undefined>(undefined);
  const [previewOpen, setPreviewOpen] = useState(false);
  const [previewContent, setPreviewContent] = useState<unknown>(null);

  const [genOpen, setGenOpen] = useState(false);

  const fetchData = useCallback(async () => {
    setLoading(true);
    try {
      const res = await listExercises({ exercise_type: typeFilter, page });
      setData(res.items);
      setTotal(res.total);
    } catch {
      // handled by global error handler
    } finally {
      setLoading(false);
    }
  }, [typeFilter, page]);

  useEffect(() => {
    fetchData();
  }, [fetchData]);

  const handlePreview = (record: GeneratedResource) => {
    try {
      setPreviewContent(
        typeof record.content_json === 'string'
          ? JSON.parse(record.content_json)
          : record.content_json,
      );
    } catch {
      setPreviewContent(record.content_json);
    }
    setPreviewOpen(true);
  };

  const columns: ColumnsType<GeneratedResource> = [
    {
      title: '题型',
      dataIndex: ['content_json', 'exercise_type'],
      width: 140,
      render: (t: string) => {
        return <Tag color="blue">{typeLabels[t as keyof typeof typeLabels] ?? '习题'}</Tag>;
      },
    },
    {
      title: '题目',
      dataIndex: 'title',
      width: 280,
      ellipsis: true,
    },
    {
      title: '章节 · 知识点',
      width: 220,
      ellipsis: true,
      render: (_, row) => [row.content_json.chapter, row.content_json.knowledge_point]
        .filter(v => typeof v === 'string').join(' · ') || '-',
    },
    {
      title: '创建时间',
      dataIndex: 'created_at',
      width: 180,
      render: (v: string) => (v ? new Date(v).toLocaleString('zh-CN') : '-'),
    },
    {
      title: '操作',
      width: 190,
      render: (_: unknown, record: GeneratedResource) => (
        <Space>
        <Button
          type="link"
          icon={<EyeOutlined />}
          onClick={() => handlePreview(record)}
        >
          查看
        </Button>
        {record.content_json.exercise_type === 'choice' &&
          <Button onClick={() => setReview(record)}>审核分配</Button>}
        </Space>
      ),
    },
  ];

  return (
    <Card>
      <Space wrap style={{ marginBottom: 16, width: '100%', justifyContent: 'space-between' }}>
        <Title level={4} style={{ margin: 0 }}>练习题管理</Title>
        <Space wrap>
          <Select
            allowClear
            placeholder="题型筛选"
            style={{ width: 160 }}
            value={typeFilter}
            onChange={value => { setPage(1); setTypeFilter(value); }}
            options={Object.entries(typeLabels).map(([k, v]) => ({
              value: k,
              label: v,
            }))}
          />
          <Button icon={<ReloadOutlined />} onClick={fetchData}>
            刷新
          </Button>
          <Button onClick={() => setReview('manual')}>录入单选题</Button>
          <Button
            type="primary"
            icon={<ThunderboltOutlined />}
            onClick={() => setGenOpen(true)}
          >
            生成练习题
          </Button>
        </Space>
      </Space>

      <GenerateExercises open={genOpen} close={() => setGenOpen(false)}
        refresh={() => {
          if (typeFilter || page !== 1) {
            setTypeFilter(undefined);
            setPage(1);
          } else void fetchData();
        }} />

      <Table
        rowKey="id"
        columns={columns}
        dataSource={data}
        loading={loading}
        scroll={{ x: 1010 }}
        pagination={{ pageSize: 20, current: page, total, showSizeChanger: false, onChange: setPage }}
      />
      {review && <ChoiceReview resource={review === 'manual' ? undefined : review} close={() => setReview(undefined)} />}

      {/* Preview Modal */}
      <Modal
        title="练习题内容"
        open={previewOpen}
        onCancel={() => setPreviewOpen(false)}
        footer={null}
        width={720}
      >
        <pre style={{ maxHeight: 500, overflow: 'auto', whiteSpace: 'pre-wrap' }}>
          {JSON.stringify(previewContent, null, 2)}
        </pre>
      </Modal>

    </Card>
  );
}
