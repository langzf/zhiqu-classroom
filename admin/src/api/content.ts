import axios from 'axios';
import type { ApiResponse, PaginatedData } from '@zhiqu/shared';
import type { Textbook, Chapter, KnowledgePoint, GeneratedResource } from '@zhiqu/shared';
import { client, unwrap, unwrapPaged, unwrapList } from './client';

// ── 教材 ──

const books = '/admin/content/textbooks';

export function listTextbooks(params: { page?: number; page_size?: number; subject?: string; grade_range?: string } = {}) {
  return unwrapPaged<Textbook>(client.get(books, { params }));
}

export function getTextbook(id: string) {
  return unwrap<Textbook & { chapters: Chapter[] }>(client.get(books + '/' + id));
}

export function deleteTextbook(id: string) {
  return client.delete(books + '/' + id);
}

export function triggerParse(id: string) {
  return unwrap<Textbook>(client.post(books + '/' + id + '/parse'));
}

export function uploadTextbook(data: FormData, progress: (percent: number) => void) {
  return unwrap<Textbook>(client.post(books + '/upload', data, {
    timeout: 180000,
    headers: { 'Content-Type': 'multipart/form-data' },
    onUploadProgress: ({ loaded, total }) => { if (total) progress(Math.round(100 * loaded / total)); },
  }));
}

export function contentError(error: unknown, fallback: string) {
  if (!axios.isAxiosError(error)) return fallback;
  if (error.response?.status === 413) return '文件过大，请分册后上传';
  if (error.code === 'ECONNABORTED') return '请求超时，请先刷新查看是否已提交';
  return error.response?.data?.message || fallback;
}

// ── 章节 ──

export type PointDraft = Pick<KnowledgePoint, 'title' | 'difficulty' | 'description'>;

export function suggestPoints(chapterId: string) {
  return unwrap<PointDraft[]>(client.post('/admin/content/chapters/' + chapterId + '/suggestions'));
}

export function createKnowledgePoint(chapterId: string, data: PointDraft) {
  return unwrap<KnowledgePoint>(client.post('/admin/content/knowledge-points', { ...data, chapter_id: chapterId }));
}

export function listKnowledgePoints(chapterId: string) {
  return unwrapList<KnowledgePoint>(client.get('/admin/content/chapters/' + chapterId + '/knowledge-points'));
}

export function updateKnowledgePoint(kpId: string, data: Partial<{ name: string; description: string; difficulty: number }>) {
  return unwrap(client.patch<ApiResponse<KnowledgePoint>>(`/admin/content/knowledge-points/${kpId}`, data));
}

export function deleteKnowledgePoint(kpId: string) {
  return client.delete(`/admin/content/knowledge-points/${kpId}`);
}

// ── 资源生成 ──

export function generateResource(kpId: string, data: { resource_type?: string; template_id?: string }) {
  return unwrap(client.post<ApiResponse<GeneratedResource>>(`/admin/content/knowledge-points/${kpId}/generate-resource`, data));
}

export function listResources(kpId: string) {
  return unwrapList(client.get<ApiResponse<GeneratedResource[]>>(`/admin/content/knowledge-points/${kpId}/resources`));
}

// ── 习题 ──

export function generateExercises(data: { knowledge_point_id: string; count?: number; exercise_type?: string }) {
  return unwrap<GeneratedResource[]>(client.post('/admin/content/exercises/generate', data));
}

export function createExercise(data: { knowledge_point_id: string; question: string; exercise_type: string; options?: unknown; answer: string; explanation?: string }) {
  return unwrap(client.post<ApiResponse<unknown>>('/admin/content/exercises', data));
}

export function listExercises(params: { knowledge_point_id?: string; exercise_type?: string; page?: number; page_size?: number } = {}) {
  return unwrap<PaginatedData<GeneratedResource>>(client.get('/admin/content/exercises', { params }));
}

export interface ExerciseTopic { id: string; title: string; book: string; grade_range: string }
export function exerciseTopics(query = '') {
  return unwrap<ExerciseTopic[]>(client.get('/admin/content/exercise-topics', { params: { query } }));
}

// ── 提示词模板 ──

export function createPromptTemplate(data: { name: string; template: string; scene?: string }) {
  return unwrap(client.post<ApiResponse<unknown>>('/admin/content/prompt-templates', data));
}

export function listPromptTemplates(params: { scene?: string; page?: number; page_size?: number } = {}) {
  return unwrapPaged<unknown>(client.get('/admin/content/prompt-templates', { params }));
}

export function getPromptTemplate(id: string) {
  return unwrap(client.get<ApiResponse<unknown>>(`/admin/content/prompt-templates/${id}`));
}

export function updatePromptTemplate(id: string, data: Partial<{ name: string; template: string; scene: string }>) {
  return unwrap(client.patch<ApiResponse<unknown>>(`/admin/content/prompt-templates/${id}`, data));
}

export function deletePromptTemplate(id: string) {
  return client.delete(`/admin/content/prompt-templates/${id}`);
}
