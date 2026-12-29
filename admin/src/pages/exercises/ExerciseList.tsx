import { useEffect, useRef, useState } from 'react';
import {
  Alert, Button, DatePicker, Empty, Input, Select, Space, Table, Tabs, Tag, Tooltip, Typography,
} from 'antd';
import { EditOutlined, ReloadOutlined, SearchOutlined, ThunderboltOutlined, UndoOutlined } from '@ant-design/icons';
import type { ColumnsType } from 'antd/es/table';
import {
  bookTopics, exerciseBooks, listExercises, type BookTopic, type ExerciseBook,
  type ExercisePage, type ExerciseQuery, type ExerciseRow,
} from '@/api/content';
import GenerateExercises from './GenerateExercises';
import ChoiceReview from './ChoiceReview';
import ExercisePreview, { bookInfo, Difficulty, levels, textOf, TypeTag, typeLabels } from './ExercisePreview';
import './ExerciseList.css';

const initial: ExerciseQuery = { page: 1, page_size: 20, order: 'newest' };
const searchable = { showSearch: true, optionFilterProp: 'label', allowClear: true };

export default function ExerciseList() {
  const [filters, setFilters] = useState(initial);
  const [search, setSearch] = useState('');
  const [result, setResult] = useState<ExercisePage>();
  const [loading, setLoading] = useState(true);
  const [failed, setFailed] = useState(false);
  const [refresh, setRefresh] = useState(0);
  const [catalogRevision, setCatalogRevision] = useState(0);
  const [books, setBooks] = useState<ExerciseBook[]>([]);
  const [topics, setTopics] = useState<BookTopic[]>([]);
  const [catalogError, setCatalogError] = useState(false);
  const [genOpen, setGenOpen] = useState(false);
  const [review, setReview] = useState<ExerciseRow | 'manual'>();
  const [preview, setPreview] = useState<number>();
  const [resetKey, setResetKey] = useState(0);

  const pendingRefresh = useRef(false);

  // A batch can add newer rows while the administrator is reading an answer.
  function refreshBatch() {
    if (preview !== undefined) pendingRefresh.current = true;
    else setRefresh(n => n + 1);
  }

  useEffect(() => {
    if (preview === undefined && pendingRefresh.current) {
      pendingRefresh.current = false;
      setRefresh(n => n + 1);
    }
  }, [preview]);

  function change(patch: ExerciseQuery) {
    setPreview(undefined);
    setFilters(prev => ({ ...prev, page: 1, ...patch }));
  }

  function reset(batch_id?: string) {
    setSearch('');
    setPreview(undefined);
    setFilters({ ...initial, batch_id, page_size: filters.page_size });
    setResetKey(n => n + 1);
  }

  useEffect(() => {
    let live = true;
    setTopics([]);
    setCatalogError(false);
    Promise.all([exerciseBooks(), filters.textbook_id ? bookTopics(filters.textbook_id) : Promise.resolve([])])
      .then(([rows, points]) => { if (live) { setBooks(rows); setTopics(points); } })
      .catch(() => { if (live) setCatalogError(true); });
    return () => { live = false; };
  }, [filters.textbook_id, catalogRevision]);

  useEffect(() => {
    let live = true;
    setLoading(true);
    setFailed(false);
    listExercises(filters)
      .then(page => { if (live) setResult(page); })
      .catch(() => { if (live) { setPreview(undefined); setFailed(true); } })
      .finally(() => { if (live) setLoading(false); });
    return () => { live = false; };
  }, [filters, refresh]);

  useEffect(() => {
    const timer = setTimeout(() => {
      if (search.trim() !== (filters.query ?? '')) change({ query: search.trim() || undefined });
    }, 350);
    return () => clearTimeout(timer);
  }, [search, filters.query]);

  const counts = result?.type_counts ?? {};
  const chapters = new Map(topics.map(t => [t.chapter_id, t.chapter]));
  const points = topics.filter(t => !filters.chapter_id || t.chapter_id === filters.chapter_id);
  const current = filters.page ?? 1;
  const size = filters.page_size ?? 20;
  const row = preview === undefined ? undefined : result?.items[preview];
  const total = result?.total ?? 0;
  function move(offset: number) {
    const index = (preview ?? 0) + offset;
    if (index < 0 || index >= size) {
      setLoading(true);
      setFilters(prev => ({ ...prev, page: current + offset }));
      setPreview(index < 0 ? size - 1 : 0);
    } else setPreview(index);
  }

  const columns: ColumnsType<ExerciseRow> = [
    {
      title: '题目', key: 'question',
      render: (_, item, index) => <button type="button" className="bank-question" onClick={() => setPreview(index)}>
        {textOf(item.content_json.question) || item.title}
      </button>,
    },
    { title: '题型', width: 90, render: (_, item) => <TypeTag row={item} /> },
    { title: '难度', width: 108, render: (_, item) => <Difficulty row={item} /> },
    {
      title: '教材 / 年级', width: 166,
      render: (_, item) => <div className="bank-source">
        <span title={item.book}>{item.book}</span><small>{bookInfo(item)}</small>
      </div>,
    },
    {
      title: '知识点 / 章节', width: 182,
      render: (_, item) => <div className="bank-source">
        <span title={item.knowledge_point}>{item.knowledge_point}</span><small title={item.chapter}>{item.chapter}</small>
      </div>,
    },
    {
      title: '创建时间', width: 124, sorter: true, sortDirections: ['descend', 'ascend', 'descend'],
      sortOrder: filters.order === 'oldest' ? 'ascend' : 'descend',
      render: (_, item) => {
        const time = new Date(item.created_at);
        return <div className="bank-source">
          <span>{time.toLocaleDateString('zh-CN')}</span>
          <small>{time.toLocaleTimeString('zh-CN', { hour: '2-digit', minute: '2-digit', hour12: false })}</small>
        </div>;
      },
    },
    {
      title: '操作', width: 145, fixed: 'right',
      render: (_, item, index) => <Space size={6}>
        <Button size="small" type="link" onClick={() => setPreview(index)}>查看</Button>
        {item.content_json.exercise_type === 'choice' &&
          <Button size="small" type="link" onClick={() => setReview(item)}>审核分配</Button>}
      </Space>,
    },
  ];

  return <div className="exercise-bank">
    <div className="bank-toolbar">
      <Typography.Title level={4} style={{ margin: 0 }}>练习题管理</Typography.Title>
      <Space wrap>
        <Tooltip title="刷新题库"><Button aria-label="刷新题库" icon={<ReloadOutlined />} onClick={() => { setRefresh(n => n + 1); setCatalogRevision(n => n + 1); }} /></Tooltip>
        <Button icon={<EditOutlined />} onClick={() => setReview('manual')}>录入单选题</Button>
        <Button type="primary" icon={<ThunderboltOutlined />} onClick={() => setGenOpen(true)}>生成练习题</Button>
      </Space>
    </div>

    <Tabs activeKey={filters.exercise_type ?? 'all'} onChange={key => change({ exercise_type: key === 'all' ? undefined : key })}
      items={Object.entries({ all: '全部题目', ...typeLabels }).map(([key, label]) => ({
        key, label: <span>{label}<span className="bank-count">
          {key === 'all' ? Object.values(counts).reduce((sum, n) => sum + n, 0) : counts[key] ?? 0}
        </span></span>,
      }))} />

    <div className="bank-filters">
      <Input allowClear aria-label="搜索题干或知识点" prefix={<SearchOutlined />} maxLength={100}
        placeholder="搜索题干或知识点" value={search} onChange={e => setSearch(e.target.value)} />
      <Select {...searchable} aria-label="教材" placeholder="全部教材" value={filters.textbook_id}
        options={books.map(b => ({ label: `${b.title} · ${bookInfo(b)}`, value: b.id }))}
        popupMatchSelectWidth={320}
        onChange={textbook_id => change({ textbook_id, chapter_id: undefined, knowledge_point_id: undefined })} />
      <Select {...searchable} aria-label="章节" placeholder="全部章节" disabled={!filters.textbook_id}
        value={filters.chapter_id} options={Array.from(chapters, ([value, label]) => ({ value, label }))}
        onChange={chapter_id => change({ chapter_id, knowledge_point_id: undefined })} />
      <Select {...searchable} aria-label="知识点" placeholder="全部知识点" disabled={!filters.textbook_id}
        value={filters.knowledge_point_id} onChange={knowledge_point_id => change({ knowledge_point_id })}
        options={points.map(t => ({ label: filters.chapter_id ? t.title : t.chapter + ' · ' + t.title, value: t.id }))} />
      <Select allowClear aria-label="难度" placeholder="全部难度" value={filters.difficulty}
        options={levels.slice(1).map((label, i) => ({ label: (i + 1) + ' · ' + label, value: i + 1 }))}
        onChange={difficulty => change({ difficulty })} />
      <DatePicker.RangePicker key={resetKey} inputReadOnly placeholder={['开始日期', '结束日期']}
        onChange={range => change({ since: range?.[0]?.startOf('day').toISOString(),
          until: range?.[1]?.add(1, 'day').startOf('day').toISOString() })} />
      <Button type="text" icon={<UndoOutlined />} onClick={() => reset()}>重置</Button>
    </div>
    {filters.batch_id && <Tag closable onClose={() => change({ batch_id: undefined })}>
      生成批次 · {filters.batch_id.slice(-8)}</Tag>}
    {catalogError && <Alert type="warning" message="教材目录加载失败，请刷新题库" />}
    <GenerateExercises open={genOpen} close={() => setGenOpen(false)}
      refresh={refreshBatch} filterBatch={reset} />

    {failed ? <Alert type="error" message="练习题加载失败" action={<Button onClick={() => setRefresh(n => n + 1)}>重试</Button>} />
      : <Table<ExerciseRow> rowKey="id" size="middle" columns={columns} dataSource={result?.items}
        loading={loading} scroll={{ x: 1050 }} locale={{ emptyText: <Empty image={Empty.PRESENTED_IMAGE_SIMPLE}
          description="没有符合条件的练习题" /> }}
        onChange={(pagination, _, sorter, extra) => {
          if (extra.action === 'sort' && !Array.isArray(sorter)) {
            change({ order: sorter.order === 'ascend' ? 'oldest' : 'newest' });
          } else change({ page: pagination.pageSize === size ? pagination.current : 1, page_size: pagination.pageSize });
        }}
        pagination={{ pageSize: size, current, total, showSizeChanger: true,
          pageSizeOptions: [10, 20, 50, 100], showTotal: n => `共 ${n} 题` }} />}
    {row && preview !== undefined && !loading && !failed && <ExercisePreview key={row.id} row={row}
      number={(current - 1) * size + preview + 1} total={total} close={() => setPreview(undefined)} move={move}
      review={() => { setPreview(undefined); setReview(row); }}
      filterBatch={reset} />}
    {review && <ChoiceReview resource={review === 'manual' ? undefined : review} close={() => setReview(undefined)} />}
  </div>;
}
