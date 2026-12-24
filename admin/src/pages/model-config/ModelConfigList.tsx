import { useState, useEffect, useCallback } from 'react';
import { Table, Button, Space, Modal, Form, Input, InputNumber, Switch, Select, Tag, message, Popconfirm, Tooltip, Dropdown } from 'antd';
import { PlusOutlined, EditOutlined, DeleteOutlined, ReloadOutlined, ApiOutlined, ExperimentOutlined } from '@ant-design/icons';
import { isAxiosError } from 'axios';
import type { ColumnsType } from 'antd/es/table';
import {
  listModelConfigs,
  testModelConfig,
  testModelTools,
  getToolReadiness,
  type ToolProbeCase,
  createModelConfig,
  updateModelConfig,
  deleteModelConfig,
  listProviders,
  type ModelConfig,
  type ModelProvider,
} from '@/api/model-config';

const probeLabels: Record<ToolProbeCase, string> = {
  single: '单工具往返', parallel: '双调用逆序回填', error: '工具错误回填',
};

const protocols = [
  { value: 'chat_completions', label: 'Chat Completions' },
  { value: 'responses', label: 'Responses API' },
];

const CAPABILITIES = [
  { value: 'chat', label: '对话 (chat)' },
  { value: 'completion', label: '补全 (completion)' },
  { value: 'embedding', label: '向量化 (embedding)' },
  { value: 'vision', label: '多模态 (vision)' },
  { value: 'function_calling', label: '工具调用 (function_calling)' },
  { value: 'json_mode', label: 'JSON 模式' },
];

export default function ModelConfigList() {
  const [data, setData] = useState<ModelConfig[]>([]);
  const [providers, setProviders] = useState<ModelProvider[]>([]);
  const [loading, setLoading] = useState(false);
  const [total, setTotal] = useState(0);
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(20);
  const [filterProvider, setFilterProvider] = useState<string | undefined>();
  const [modalOpen, setModalOpen] = useState(false);
  const [editing, setEditing] = useState<ModelConfig | null>(null);
  const [submitting, setSubmitting] = useState(false);
  const [testing, setTesting] = useState<string>();
  const [form] = Form.useForm();

  const fetchProviders = useCallback(async () => {
    try {
      const res = await listProviders({ page: 1, size: 100 });
      setProviders(res.items);
    } catch {
      // silent
    }
  }, []);

  const fetchData = useCallback(async () => {
    setLoading(true);
    try {
      const res = await listModelConfigs({ provider_id: filterProvider, page, size: pageSize });
      setData(res.items);
      setTotal(res.total);
    } catch {
      message.error('加载模型配置列表失败');
    } finally {
      setLoading(false);
    }
  }, [page, pageSize, filterProvider]);

  useEffect(() => { fetchProviders(); }, [fetchProviders]);
  useEffect(() => { fetchData(); }, [fetchData]);

  const providerMap = new Map(providers.map((p) => [p.id, p]));

  const openCreate = () => {
    setEditing(null);
    form.resetFields();
    form.setFieldsValue({
      is_active: true, sort_order: 0, capabilities: ['chat'],
      api_protocol: 'chat_completions', stream_enabled: true, timeout_seconds: 60, max_retries: 2,
    });
    setModalOpen(true);
  };

  const openEdit = (record: ModelConfig) => {
    setEditing(record);
    form.setFieldsValue({
      provider_id: record.provider_id,
      api_protocol: record.api_protocol,
      stream_enabled: record.stream_enabled,
      timeout_seconds: record.timeout_seconds,
      max_retries: record.max_retries,
      model_name: record.model_name,
      display_name: record.display_name,
      capabilities: record.capabilities,
      default_params: record.default_params ? JSON.stringify(record.default_params, null, 2) : '',
      is_active: record.is_active,
      sort_order: record.sort_order,
    });
    setModalOpen(true);
  };

  const handleSubmit = async () => {
    try {
      const values = await form.validateFields();
      setSubmitting(true);

      const payload: Parameters<typeof createModelConfig>[0] = {
        provider_id: values.provider_id,
        model_name: values.model_name.trim(),
        api_protocol: values.api_protocol,
        stream_enabled: values.stream_enabled,
        timeout_seconds: values.timeout_seconds,
        max_retries: values.max_retries,
        default_params: {},
        display_name: values.display_name,
        capabilities: values.capabilities || [],
        is_active: values.is_active,
        sort_order: values.sort_order ?? 0,
      };

      if (values.default_params) {
        try {
          payload.default_params = JSON.parse(values.default_params);
        } catch {
          message.error('默认参数 JSON 格式错误');
          setSubmitting(false);
          return;
        }
      }

      if (editing) {
        await updateModelConfig(editing.id, payload);
        message.success('更新成功');
      } else {
        await createModelConfig(payload);
        message.success('创建成功');
      }
      setModalOpen(false);
      fetchData();
    } catch (error) {
      if (isAxiosError(error)) message.error(error.response?.data?.message || '保存模型配置失败');
    } finally {
      setSubmitting(false);
    }
  };

  const handleTest = async (record: ModelConfig) => {
    setTesting(record.id);
    try {
      const result = await testModelConfig(record);
      message.success(`${result.model} 测试成功，耗时 ${result.duration_ms} ms`);
    } catch (error) {
      const reason = isAxiosError(error) && error.response?.data?.message;
      message.error(reason || '模型测试失败，请检查网络和服务状态', 8);
    } finally {
      setTesting(undefined);
    }
  };

  const showToolStatus = async (record: ModelConfig) => {
    try {
      const { ready, checks } = await getToolReadiness(record.id);
      Modal.info({
        title: record.model_name + (ready ? ' · 工具验证通过' : ' · 工具验证未就绪'),
        width: 540,
        content: <Space direction="vertical">
          {(Object.keys(probeLabels) as ToolProbeCase[]).map((key) => {
            const item = checks[key];
            const status = !item ? '未验证' : item.valid ? '通过' : item.passed ? '已过期' : '失败';
            return <div key={key}>
              <Tag color={item?.valid ? 'success' : 'default'}>{status}</Tag>
              {probeLabels[key]} {item && new Date(item.checked_at).toLocaleString()}
              {item?.reason && <div>{item.reason}</div>}
            </div>;
          })}
        </Space>,
      });
    } catch {
      message.error('无法读取工具验证记录');
    }
  };

  const handleProbe = async (record: ModelConfig, scenario: ToolProbeCase) => {
    setTesting('probe:' + record.id);
    try {
      const result = await testModelTools(record.id, scenario);
      const label = [result.model, result.api_protocol, result.stream ? '流式' : '非流式'].join(' / ');
      const detail = `${label}，耗时 ${result.duration_ms} ms`;
      if (result.passed) message.success('工具验证通过：' + detail, 6);
      else message.error(`${detail}：${result.reason || '校验失败'}`, 8);
    } catch (error) {
      message.error((isAxiosError(error) && error.response?.data?.message) || '工具验证请求失败', 8);
    } finally {
      setTesting(undefined);
    }
  };

  const handleDelete = async (id: string) => {
    try {
      await deleteModelConfig(id);
      message.success('已删除');
      fetchData();
    } catch {
      message.error('删除失败');
    }
  };

  const columns: ColumnsType<ModelConfig> = [
    {
      title: '显示名称',
      dataIndex: 'display_name',
      width: 200,
    },
    {
      title: '模型名',
      dataIndex: 'model_name',
      width: 200,
      render: (v: string) => <code>{v}</code>,
    },
    {
      title: '调用协议',
      dataIndex: 'api_protocol',
      width: 175,
      render: (v: string) => protocols.find((p) => p.value === v)?.label || v,
    },
    {
      title: '供应商',
      dataIndex: 'provider_id',
      width: 160,
      render: (v: string) => {
        const p = providerMap.get(v);
        return p ? p.name : <span style={{ color: '#999' }}>{v.slice(0, 8)}…</span>;
      },
    },
    {
      title: '能力',
      dataIndex: 'capabilities',
      render: (caps: string[]) => (
        <Space size={[0, 4]} wrap>
          {caps.map((c) => <Tag key={c} color="blue">{c}</Tag>)}
        </Space>
      ),
    },
    {
      title: '默认参数',
      dataIndex: 'default_params',
      ellipsis: true,
      width: 180,
      render: (v: Record<string, unknown>) => {
        if (!v || Object.keys(v).length === 0) return <span style={{ color: '#999' }}>-</span>;
        const text = JSON.stringify(v);
        return <Tooltip title={<pre style={{ margin: 0, maxWidth: 400, whiteSpace: 'pre-wrap' }}>{JSON.stringify(v, null, 2)}</pre>}><code>{text.length > 40 ? text.slice(0, 40) + '…' : text}</code></Tooltip>;
      },
    },
    {
      title: '状态',
      dataIndex: 'is_active',
      width: 80,
      render: (v: boolean) => <Tag color={v ? 'green' : 'default'}>{v ? '启用' : '禁用'}</Tag>,
    },
    {
      title: '排序',
      dataIndex: 'sort_order',
      width: 70,
    },
    {
      title: '操作',
      width: 222,
      fixed: 'right',
      render: (_, record) => (
        <Space size="small">
          <Tooltip title="发送一次真实对话测试，可能产生费用">
            <Button aria-label="测试模型" size="small" icon={<ApiOutlined />}
              disabled={!!testing} loading={testing === record.id}
              onClick={() => handleTest(record)} />
          </Tooltip>
          <Dropdown trigger={['click']} disabled={!!testing} menu={{
            items: [
              { key: 'status', label: '查看验证状态' },
              { type: 'divider' },
              ...Object.entries(probeLabels).map(([key, label]) => ({ key, label })),
            ],
            onClick: ({ key }) => key === 'status'
              ? showToolStatus(record) : handleProbe(record, key as ToolProbeCase),
          }}>
            <Button aria-label="验证工具调用" size="small" icon={<ExperimentOutlined />}
              title="验证工具调用，每次最多请求模型两次，可能产生费用"
              disabled={!!testing} loading={testing === 'probe:' + record.id} />
          </Dropdown>
          <Button type="link" size="small" icon={<EditOutlined />} onClick={() => openEdit(record)}>编辑</Button>
          <Popconfirm title="确认删除此模型配置？" onConfirm={() => handleDelete(record.id)} okText="删除" cancelText="取消">
            <Button type="link" size="small" danger icon={<DeleteOutlined />}>删除</Button>
          </Popconfirm>
        </Space>
      ),
    },
  ];

  return (
    <div>
      <Space style={{ marginBottom: 16 }}>
        <Button type="primary" icon={<PlusOutlined />} onClick={openCreate}>新建模型配置</Button>
        <Button icon={<ReloadOutlined />} onClick={fetchData}>刷新</Button>
        <Select
          allowClear
          placeholder="按供应商筛选"
          style={{ width: 200 }}
          value={filterProvider}
          onChange={(v) => { setFilterProvider(v); setPage(1); }}
          options={providers.map((p) => ({ value: p.id, label: p.name }))}
        />
      </Space>

      <Table
        rowKey="id"
        columns={columns}
        scroll={{ x: 1260 }}
        dataSource={data}
        loading={loading}
        pagination={{
          current: page,
          pageSize,
          total,
          showSizeChanger: true,
          onChange: (p, ps) => { setPage(p); setPageSize(ps); },
        }}
      />

      <Modal
        title={editing ? '编辑模型配置' : '新建模型配置'}
        open={modalOpen}
        onCancel={() => setModalOpen(false)}
        onOk={handleSubmit}
        confirmLoading={submitting}
        width={600}
        destroyOnClose
      >
        <Form form={form} layout="vertical">
          <Form.Item name="provider_id" label="供应商" rules={[{ required: true, message: '请选择供应商' }]}>
            <Select
              placeholder="选择供应商"
              options={providers.filter((p) => p.is_active).map((p) => ({ value: p.id, label: p.name }))}
            />
          </Form.Item>
          <Form.Item name="model_name" label="模型名称" tooltip="须与上游模型 ID 大小写一致" rules={[{ required: true, whitespace: true, message: '请输入模型名称' }]}>
            <Input placeholder="如 gpt-4o, claude-3.5-sonnet" />
          </Form.Item>
          <Form.Item name="display_name" label="显示名称" rules={[{ required: true, message: '请输入显示名称' }]}>
            <Input placeholder="如 GPT-4o（主力）" />
          </Form.Item>
          <Form.Item name="api_protocol" label="调用协议" rules={[{ required: true }]}>
            <Select options={protocols} />
          </Form.Item>
          <Space size="large" wrap>
            <Form.Item name="stream_enabled" label="上游流式输出" valuePropName="checked">
              <Switch />
            </Form.Item>
            <Form.Item name="timeout_seconds" label="超时（秒）" rules={[{ required: true }]}>
              <InputNumber min={1} max={300} precision={0} />
            </Form.Item>
            <Form.Item name="max_retries" label="最大重试次数" rules={[{ required: true }]}>
              <InputNumber min={0} max={5} precision={0} />
            </Form.Item>
          </Space>
          <Form.Item name="capabilities" label="能力标签">
            <Select mode="multiple" placeholder="选择模型能力" options={CAPABILITIES} />
          </Form.Item>
          <Form.Item name="default_params" label="默认参数（JSON）">
            <Input.TextArea rows={3} placeholder='{"temperature": 0.7, "max_tokens": 2048}' />
          </Form.Item>
          <Form.Item name="sort_order" label="排序" initialValue={0}>
            <InputNumber min={0} style={{ width: '100%' }} />
          </Form.Item>
          <Form.Item name="is_active" label="启用" valuePropName="checked" initialValue={true}>
            <Switch />
          </Form.Item>
        </Form>
      </Modal>
    </div>
  );
}
