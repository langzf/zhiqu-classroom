import { useEffect, useState } from 'react';
import { Alert, Form, Input, Modal, Select, message } from 'antd';
import type { GeneratedResource } from '@zhiqu/shared';
import { client, unwrap } from '@/api/client';
import { exerciseTopics } from '@/api/content';

interface Draft {
  student_id: string;
  knowledge_point_id: string;
  question: string;
  options: string;
  correct_index: number;
  explanation: string;
}
type Option = { label: string; value: string };
type Student = { id: string; nickname: string; grade?: string };
const required = [{ required: true, message: '请填写此项' }];
const splitOptions = (text: string) => text.split(/\r?\n/).map(s => s.trim()).filter(Boolean);

export default function ChoiceReview({ resource, close }: { resource?: GeneratedResource; close: () => void }) {
  const source = resource?.content_json;
  const [form] = Form.useForm<Draft>();
  const [topics, setTopics] = useState<Option[]>([]);
  const [students, setStudents] = useState<Option[]>([]);
  const [search, setSearch] = useState('');
  const [student, setStudent] = useState('');
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');
  const options = splitOptions(Form.useWatch('options', form) ?? '');

  useEffect(() => {
    let live = true;
    const timer = setTimeout(() => {
      exerciseTopics(search).then(rows => {
        if (!live) return;
        const options = rows.map(t => ({ value: t.id, label: t.book + ' · ' + t.title + ' · ' + t.grade_range }));
        if (!search && resource?.knowledge_point_id && typeof source?.knowledge_point === 'string'
          && !options.some(o => o.value === resource.knowledge_point_id)) {
          options.unshift({ value: resource.knowledge_point_id,
            label: [source.book, source.chapter, source.knowledge_point].filter(Boolean).join(' · ') });
        }
        setTopics(options);
      }).catch(() => { if (live) setError('知识点加载失败'); });
    }, 200);
    return () => { live = false; clearTimeout(timer); };
  }, [search, resource, source]);

  useEffect(() => {
    let live = true;
    const timer = setTimeout(() => {
      unwrap<{ items: Student[] }>(client.get('/admin/users', {
        params: { role: 'student', is_active: true, keyword: student, page_size: 100 },
      })).then(data => {
        if (live) setStudents(data.items.map(s => ({
          value: s.id, label: [s.nickname, s.grade || '未设置年级', s.id.slice(-6)].join(' · '), disabled: !s.grade,
        })));
      }).catch(() => { if (live) setError('学生列表加载失败'); });
    }, 200);
    return () => { live = false; clearTimeout(timer); };
  }, [student]);

  async function submit(data: Draft) {
    if (saving) return;
    setSaving(true);
    setError('');
    try {
      await unwrap(client.post('/admin/learning/choices', { ...data, options: splitOptions(data.options) }));
      message.success('单选题已审核并分配');
      close();
    } catch (e) {
      const reason = (e as { response?: { data?: { message?: string } } }).response?.data?.message;
      setError(reason || '分配失败，请核对学生年级、题目与答案');
      setSaving(false);
    }
  }

  return <Modal open title="单选题审核" onOk={() => form.submit()} onCancel={close}
    confirmLoading={saving} okText="审核并分配" cancelText="取消" maskClosable={false} closable={!saving}
    cancelButtonProps={{ disabled: saving }} keyboard={!saving}>
    <Form form={form} layout="vertical" disabled={saving} onFinish={submit} initialValues={{
      knowledge_point_id: resource?.knowledge_point_id,
      question: typeof source?.question === 'string' ? source.question : '',
      options: Array.isArray(source?.options) ? source.options.filter(s => typeof s === 'string')
        .map(s => s.replace(/^[A-F][.、:：]\s*/, '')).join('\n') : '',
      explanation: typeof source?.explanation === 'string' ? source.explanation : '',
    }}>
      <Form.Item label="学生" name="student_id" rules={required}>
        <Select showSearch filterOption={false} onSearch={setStudent} options={students} placeholder="搜索学生" />
      </Form.Item>
      <Form.Item label="知识点" name="knowledge_point_id" rules={required}>
        <Select showSearch filterOption={false} onSearch={setSearch} options={topics} placeholder="搜索知识点" />
      </Form.Item>
      <Form.Item label="题干" name="question" rules={required}>
        <Input.TextArea maxLength={500} autoSize={{ minRows: 2, maxRows: 5 }} />
      </Form.Item>
      <Form.Item label="选项（每行一个）" name="options" rules={[{ validator: async (_, value) => {
        const items = splitOptions(value || '');
        if (items.length < 2 || items.length > 6 || items.length !== new Set(items).size || items.some(s => s.length > 200))
          throw new Error('需要 2 至 6 个不同选项，每项不超过 200 字');
      } }]}>
        <Input.TextArea rows={4} onChange={() => form.setFieldValue('correct_index', undefined)} />
      </Form.Item>
      <Form.Item label="正确答案" name="correct_index" rules={required}>
        <Select options={options.map((text, i) => ({ value: i, label: 'ABCDEF'[i] + '. ' + text }))} />
      </Form.Item>
      <Form.Item label="解析" name="explanation" rules={required}>
        <Input.TextArea maxLength={500} rows={2} />
      </Form.Item>
      {error && <Alert type="error" message={error} showIcon />}
    </Form>
  </Modal>;
}
