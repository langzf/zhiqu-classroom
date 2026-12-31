import { useEffect, useState } from 'react';
import { Button, Empty, Modal, Spin } from 'antd';
import type { KnowledgePoint } from '@zhiqu/shared';
import { chapterPage } from '@/api/content';

export default function PageSource({ chapterId, tags }: { chapterId: string; tags?: KnowledgePoint['tags'] }) {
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
