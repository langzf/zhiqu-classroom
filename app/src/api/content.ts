import type { ApiResponse, PaginatedData } from '@zhiqu/shared';
import type { Textbook, Chapter, KnowledgePoint } from '@zhiqu/shared';
import { client, unwrap, unwrapPaged, unwrapList } from './client';
import { isAxiosError } from 'axios';
import type { Board } from '@zhiqu/shared/lesson-board';

/** ── 教材 ── */
export function listTextbooks(params: { page?: number; page_size?: number; subject?: string; grade_range?: string } = {}) {
  return client.get<ApiResponse<PaginatedData<Textbook>>>('/app/content/textbooks', { params }).then(unwrapPaged);
}

export function getTextbook(id: string) {
  return client.get<ApiResponse<Textbook & { chapters: Chapter[] }>>(`/app/content/textbooks/${id}`).then(unwrap);
}

/** ── 章节 ── */
export function listChapters(textbookId: string) {
  return client.get<ApiResponse<Chapter[]>>(`/app/content/textbooks/${textbookId}/chapters`).then(unwrapList);
}

/** ── 知识点 ── */
export type ChapterPoint = KnowledgePoint & { has_lesson: boolean; preview: boolean };
export function listKnowledgePoints(chapterId: string) {
  return client.get<ApiResponse<ChapterPoint[]>>(`/app/content/chapters/${chapterId}/knowledge-points`).then(unwrapList);
}

export function pointError(error: unknown, fallback: string) {
  if (!isAxiosError(error)) return fallback;
  const { response } = error;
  if (!response) return '网络连接失败，请检查网络后重试。';
  if (response.status === 403) return '当前账号没有操作权限，请使用学生账号。';
  if (response.status === 404) return '知识点不存在或不在当前年级范围内。';
  if (response.status === 422 && response.data?.message === '请联系管理员设置学生年级') {
    return '请联系管理员设置学生年级。';
  }
  return fallback;
}

export interface CountRow { count: number; marked: number; direction: 'left' | 'right' }
export interface PointDetail {
  id: string; title: string; description?: string; choices: number; preview: boolean;
  lesson: null | {
    version: string; goal: string; summary: string;
    steps: { title: string; text: string; row?: CountRow; board?: Board | null }[];
    quiz: { question: string; options: string[]; row?: CountRow };
  };
}
const pointUrl = (id: string) => '/app/content/knowledge-points/' + id;
export const pointLesson = (id: string) =>
  client.get<ApiResponse<PointDetail>>(pointUrl(id) + '/lesson').then(unwrap);
export const checkAnswer = (id: string, version: string, selected: number) =>
  client.post<ApiResponse<{ correct: boolean; feedback: string }>>(
    pointUrl(id) + '/lesson/' + version + '/check', { selected }).then(unwrap);
export const lessonAudio = (id: string, version: string, step: number) =>
  client.get<Blob>(pointUrl(id) + '/lesson/' + version + '/audio/' + step, { responseType: 'blob' }).then(r => r.data);
export function pointChat(id: string, body?: { request_id: string; restart: boolean }) {
  return client.request<ApiResponse<{ id: string | null; title: string; message_count: number }>>({
    url: pointUrl(id) + '/conversation', method: body ? 'post' : 'get', data: body,
  }).then(unwrap);
}

/** ── 搜索知识点 ── */
export function searchKnowledgePoints(query: string, topK?: number) {
  return client.post<ApiResponse<KnowledgePoint[]>>('/app/content/knowledge-points/search', { query, top_k: topK ?? 5 }).then(unwrapList);
}
