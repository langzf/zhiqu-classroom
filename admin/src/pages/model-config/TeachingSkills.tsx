import { useEffect, useState } from 'react';
import {
  Alert, Button, Checkbox, Input, Modal, Select, Space, Spin, Table, Tag, Tooltip, Typography, message,
} from 'antd';
import { ExperimentOutlined, ReloadOutlined, RollbackOutlined } from '@ant-design/icons';
import {
  loadSkills, previewSkills, releaseSkills, type Overview, type Release, type Skill,
} from '@/api/teaching';

const scenes: Record<string, string> = {
  free_chat: '自由提问', homework_help: '作业辅导', exploration: '知识探索', quiz: '测验', review: '复习',
};
const subjects = {
  math: '数学', chinese: '语文', english: '英语', physics: '物理', chemistry: '化学',
  biology: '生物', history: '历史', geography: '地理', politics: '政治',
};
const actions = { publish: '审核发布', disable: '停用', rollback: '回退' };
const options = (labels: Record<string, string>) =>
  Object.entries(labels).map(([value, label]) => ({ value, label }));
const keyOf = (ref: string) => ref.split('@')[0];

function reason(error: unknown) {
  const detail = (error as { response?: { data?: { message?: string } } })?.response?.data?.message;
  return typeof detail === 'string' ? detail : '操作失败，请刷新后重试';
}

export default function TeachingSkills() {
  const [state, setState] = useState<Overview>();
  const [busy, setBusy] = useState(false);
  const [refs, setRefs] = useState<string[]>([]);
  const [scene, setScene] = useState('free_chat');
  const [subject, setSubject] = useState('math');
  const [grade, setGrade] = useState(5);
  const [question, setQuestion] = useState('');
  const [preview, setPreview] = useState<Awaited<ReturnType<typeof previewSkills>>>();
  const [error, setError] = useState('');
  const current = state?.history[0];
  const builtin = !current && state?.bound;
  const active = builtin || (current && current.action !== 'disable');
  const effective = current?.skills ?? (builtin ? state.builtin_skills : []);
  const names = (items: string[]) => items.map(ref => {
    const skill = state?.catalog.find(s => s.ref === ref);
    return skill ? skill.title + ' v' + ref.split('@')[1] : ref;
  }).join('、');

  async function reload() {
    setBusy(true);
    setError('');
    setPreview(undefined);
    try {
      const next = await loadSkills();
      setState(next);
      setRefs((next.history[0]?.skills ?? next.builtin_skills ?? []).filter(ref => next.catalog.some(s => s.ref === ref)));
    } catch (e) {
      setState(undefined);
      setError(reason(e));
    } finally {
      setBusy(false);
    }
  }
  useEffect(() => { void reload(); }, []);
  useEffect(() => { setPreview(undefined); }, [refs, scene, grade, subject, question]);

  function toggle(ref: string, checked: boolean) {
    const selected = refs.filter(item => keyOf(item) !== keyOf(ref));
    if (checked) selected.push(ref);
    setRefs(state!.catalog.map(s => s.ref).filter(item => selected.includes(item)));
  }

  async function test() {
    setBusy(true);
    setPreview(undefined);
    try {
      setPreview(await previewSkills(refs, scene, subject, grade, question.trim()));
    } catch (e) {
      message.error(reason(e));
    } finally {
      setBusy(false);
    }
  }

  function confirm(action: Release['action'], source?: Release) {
    if (!state) return;
    const snapshot = state;
    const title = actions[action] + (source ? '至 v' + source.version : '教学技能');
    Modal.confirm({
      title, okText: actions[action], cancelText: '取消', okButtonProps: { danger: action === 'disable' },
      content: action === 'disable' ? '新消息将使用原有教学提示词。' : (
        <Space direction="vertical">
          <div>绑定模型：{snapshot.model_name}</div>
          <div>当前：{names(effective) || '未绑定'}</div>
          <div>变更后：{names(source?.skills ?? refs)}</div>
        </Space>
      ),
      async onOk() {
        setBusy(true);
        try {
          const result = await releaseSkills(snapshot, action, action === 'publish' ? refs : [], source?.version);
          message.success(actions[action] + '成功，版本 v' + result.version);
          await reload();
        } catch (e) {
          setError(reason(e));
          setBusy(false);
        }
      },
    });
  }

  return <Spin spinning={busy}>
    <Space direction="vertical" size="middle" style={{ width: '100%' }}>
      <Space wrap>
        <Typography.Text strong>学习助教{current && ' v' + current.version}</Typography.Text>
        {state && <>
          <Tag color={builtin || current?.compatible ? 'green' : 'default'}>
            {builtin ? '内置版本' : !current ? '未发布' : !active ? '已停用' : current.compatible ? '已发布' : '需重新审核'}
          </Tag>
          <span>{state.model_name}</span>
        </>}
        <Tooltip title="刷新配置"><Button aria-label="刷新配置" icon={<ReloadOutlined />} onClick={reload} /></Tooltip>
      </Space>
      {error && <Alert type="error" showIcon message={error} />}
      {state && <>
        {!state.bound ? <Alert type="warning" showIcon message="未找到有效的 tutor_chat 场景绑定" /> :
          current && active && !current.compatible && <Alert type="warning" showIcon message="技能或模型版本不匹配，当前使用原有教学提示词" />}
        <Table<Skill> size="small" rowKey="ref" dataSource={state.catalog} pagination={false}
          scroll={{ x: 670 }} expandable={{ expandedRowRender: skill => <Space direction="vertical">
            <div>{skill.body}</div>
            <Typography.Text type="secondary">关键词：{skill.keywords.join('、')}</Typography.Text>
            <Button type="link" style={{ padding: 0 }} onClick={() => {
              toggle(skill.ref, true);
              setQuestion(skill.example);
              setSubject(skill.subject ?? 'math');
              setScene('free_chat');
              setGrade(Math.min(skill.grades[1], Math.max(grade, skill.grades[0])));
            }}>试用样例：{skill.example}</Button>
          </Space> }}
          columns={[
            { title: '绑定', width: 58, render: (_, s) => <Checkbox aria-label={s.ref}
              checked={refs.includes(s.ref)} onChange={e => toggle(s.ref, e.target.checked)} /> },
            { title: '教学方法', render: (_, s) => names([s.ref]) },
            { title: '适用范围', render: (_, s) => (s.subject === 'math' ? '数学' : '全科') + ' · ' + s.grades.join('–') + ' 年级' },
            { title: '场景', render: (_, s) => s.scenes.map(key => scenes[key]).join('、') },
            { title: '摘要', dataIndex: 'summary' },
          ]} />
        <Space wrap>
          <Button type="primary" disabled={!refs.length || !state.bound || !!error}
            onClick={() => confirm('publish')}>审核发布</Button>
          {active && <Button danger onClick={() => confirm('disable')}>停用</Button>}
          {active && <Typography.Text type="secondary">{builtin ? '内置' : '已发布'}：{names(effective)}</Typography.Text>}
        </Space>
        <Typography.Title level={5}>本地试匹配</Typography.Title>
        <Space wrap>
          <Select aria-label="场景" value={scene} options={options(scenes)} onChange={setScene} />
          <Select aria-label="学科" value={subject} options={options(subjects)} onChange={setSubject} />
          <Select aria-label="年级" value={grade} onChange={setGrade} style={{ width: 104 }}
            options={Array.from({ length: 12 }, (_, i) => ({ value: i + 1, label: (i + 1) + ' 年级' }))} />
          <Input placeholder="模拟提问" style={{ width: 280, maxWidth: '100%' }} maxLength={500}
            value={question} onChange={e => setQuestion(e.target.value)} />
          <Button icon={<ExperimentOutlined />} disabled={!refs.length || !question.trim()} onClick={test}>试匹配</Button>
        </Space>
        {preview && <Alert type="info" message={names(preview.matched) || '未命中技能正文'}
          description={<div style={{ whiteSpace: 'pre-wrap' }}>{preview.guidance}</div>} />}
        <Typography.Title level={5}>发布记录</Typography.Title>
        <Table<Release> rowKey="version" size="small" dataSource={state.history} pagination={{ pageSize: 5 }}
          scroll={{ x: 640 }} columns={[
            { title: '版本', render: (_, row) => 'v' + row.version },
            { title: '操作', render: (_, row) => actions[row.action] + (row.source_version ? '至 v' + row.source_version : '') },
            { title: '教学方法', render: (_, row) => names(row.skills) || '无' },
            { title: '审核人', render: (_, row) => <Tooltip title={row.approved_by}>{row.approved_by.slice(0, 8)}</Tooltip> },
            { title: '时间', render: (_, row) => new Date(row.created_at).toLocaleString() },
            { title: '回退', render: (_, row) => row.version !== current?.version && row.compatible &&
              <Tooltip title={'回退至 v' + row.version}><Button aria-label={'回退至 v' + row.version}
                icon={<RollbackOutlined />} onClick={() => confirm('rollback', row)} /></Tooltip> },
          ]} />
      </>}
    </Space>
  </Spin>;
}
