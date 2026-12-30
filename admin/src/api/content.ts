import axios from 'axios';
import type { ApiResponse, PaginatedData } from '@zhiqu/shared';
import type { ExerciseType, Textbook, Chapter, KnowledgePoint, GeneratedResource } from '@zhiqu/shared';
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

export function triggerParse(id: string, rebuild = false) {
  return unwrap<Textbook>(client.post(books + '/' + id + (rebuild ? '/reparse' : '/parse')));
}

export const TEXTBOOK_MAX_MIB = 512;
const MIB = 1024 * 1024;

export interface Transfer {
  id: string;
  received: number;
}

export async function uploadTextbook(file: File, fields: { title: string; subject: string; grade_range: string },
  transfer: Transfer, signal: AbortSignal, progress: (percent: number, retrying: boolean) => void) {
  const partBytes = file.size > 50 * MIB ? 4 * MIB : 512 * 1024;
  const extension = file.name.split('.').pop()!.toLowerCase();
  const percent = () => Math.floor(transfer.received * 100 / file.size);
  while (transfer.received < file.size) {
    const index = Math.floor(transfer.received / partBytes);
    const data = new FormData();
    data.append('file', file.slice(transfer.received, transfer.received + partBytes), 'chunk');
    data.append('size', String(file.size));
    data.append('chunk_bytes', String(partBytes));
    data.append('extension', extension);
    data.append('title', fields.title.trim());
    data.append('subject', fields.subject);
    data.append('grade_range', fields.grade_range);
    for (let attempt = 0; ; attempt++) {
      signal.throwIfAborted();
      progress(percent(), attempt > 0);
      try {
        const result = await unwrap<{ received: number; book: Textbook | null }>(
          client.post(books + '/upload/' + transfer.id + '/' + index, data, {
            timeout: transfer.received + partBytes >= file.size ? 120000 : 60000, signal, headers: { 'Content-Type': 'multipart/form-data' },
          }));
        if (result.book) return result.book;
        if (result.received === transfer.received || result.received < 0 || result.received >= file.size
          || result.received % partBytes !== 0) throw new Error('Invalid upload acknowledgement');
        transfer.received = result.received;
        break;
      } catch (error) {
        if (signal.aborted || attempt >= 2 || !axios.isAxiosError(error)) throw error;
        const code = error.response?.status;
        if (code && code < 500 && ![400, 408, 429].includes(code)) throw error;
        await new Promise(resolve => setTimeout(resolve, 800 * (attempt + 1)));
      }
    }
  }
  throw new Error('Missing upload confirmation');
}

export function contentError(error: unknown, fallback: string) {
  if (!axios.isAxiosError(error)) return fallback;
  if (error.response?.status === 413) return '文件过大，请分册后上传';
  if (error.code === 'ECONNABORTED') return '请求超时，请先刷新查看是否已提交';
  return error.response?.data?.message || fallback;
}

// ── 章节 ──

export type PointDraft = Pick<KnowledgePoint, 'title' | 'difficulty' | 'description'> & Pick<Partial<KnowledgePoint>, 'tags'>;

export async function chapterPage(chapterId: string, page: number, signal: AbortSignal) {
  const result = await client.get<Blob>('/admin/content/chapters/' + chapterId + '/pages/' + page,
    { responseType: 'blob', signal });
  if (result.data.type !== 'image/jpeg') throw new Error('Invalid textbook page');
  return result.data;
}

export function suggestPoints(chapterId: string) {
  return unwrap<PointDraft[]>(client.post('/admin/content/chapters/' + chapterId + '/suggestions', undefined, { timeout: 240000 }));
}

export function createKnowledgePoint(chapterId: string, data: PointDraft) {
  return unwrap<KnowledgePoint>(client.post('/admin/content/knowledge-points', { ...data, chapter_id: chapterId }));
}

export function listKnowledgePoints(chapterId: string) {
  return unwrapList<KnowledgePoint>(client.get('/admin/content/chapters/' + chapterId + '/knowledge-points'));
}

export function updateKnowledgePoint(kpId: string, data: PointDraft) {
  return unwrap<KnowledgePoint>(client.patch('/admin/content/knowledge-points/' + kpId, data));
}

export type ChapterReview = 'idle' | 'pending' | 'running' | 'existing' | 'approved' | 'skipped' | 'empty' | 'manual' | 'failed';
export interface KnowledgeReview {
  state: 'idle' | 'queued' | 'running' | 'done' | 'paused' | 'cancelled';
  job_id: string;
  pause_reason: 'manual' | 'errors' | null;
  entries: Record<string, { state: ChapterReview; count?: number; reason?: string }>;
}

export type ReviewAction = 'pause' | 'resume' | 'cancel';

export function controlReview(id: string, action: ReviewAction, jobId: string) {
  return unwrap<KnowledgeReview>(client.post(books + '/' + id + '/knowledge-review/' + action, { job_id: jobId }));
}

export function getReview(id: string) {
  return unwrap<KnowledgeReview>(client.get(books + '/' + id + '/knowledge-review'));
}

export function startReview(id: string, chapterIds: string[], retry: boolean) {
  return unwrap<KnowledgeReview>(client.post(books + '/' + id + '/knowledge-review', chapterIds, { params: { retry } }));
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

export type ExerciseBook = Pick<Textbook, 'id' | 'title' | 'subject' | 'grade_range'>;
export interface BookTopic { id: string; title: string; chapter_id: string; chapter: string }
export interface ExercisePlan {
  scope: 'book' | 'chapter' | 'point';
  ids: string[];
  unit: 'total' | 'chapter' | 'point';
  count: number;
  exercise_types: ExerciseType[] | null;
  difficulty: number;
}
export interface ExerciseJob {
  id: string; total: number; saved: number; state: 'queued' | 'running' | 'failed' | 'done';
  exercise_type: ExerciseType | 'auto' | 'mixed'; difficulty: number;
  exercise_types: ExerciseType[] | null;
  type_counts: Partial<Record<ExerciseType, number>>;
}

export function exerciseBooks() {
  return unwrap<ExerciseBook[]>(client.get('/admin/content/exercise-books'));
}

export function bookTopics(id: string) {
  return unwrap<BookTopic[]>(client.get(books + '/' + id + '/exercise-topics'));
}

export function exerciseJob(id: string) {
  return unwrap<ExerciseJob | null>(client.get(books + '/' + id + '/exercise-batch'));
}

export function generateExercises(id: string, data: ExercisePlan & { request_id: string; expected_total: number }) {
  return unwrap<ExerciseJob>(client.post(books + '/' + id + '/exercise-batch', data));
}

export function retryExercises(id: string, jobId: string) {
  return unwrap<ExerciseJob>(client.post(books + '/' + id + '/exercise-batch/' + jobId + '/retry'));
}

export function createExercise(data: { knowledge_point_id: string; question: string; exercise_type: string; options?: unknown; answer: string; explanation?: string }) {
  return unwrap(client.post<ApiResponse<unknown>>('/admin/content/exercises', data));
}

export interface ExerciseRow extends GeneratedResource {
  textbook_id: string;
  book: string;
  grade_range: string;
  subject: string;
  chapter_id: string;
  chapter: string;
  knowledge_point: string;
}

export interface ExerciseQuery {
  textbook_id?: string;
  chapter_id?: string;
  knowledge_point_id?: string;
  exercise_type?: string;
  query?: string;
  difficulty?: number;
  since?: string;
  until?: string;
  batch_id?: string;
  order?: 'oldest' | 'newest';
  page?: number;
  page_size?: number;
}

export type ExercisePage = PaginatedData<ExerciseRow> & { type_counts: Record<string, number> };

export function listExercises(params: ExerciseQuery = {}) {
  return unwrap<ExercisePage>(client.get('/admin/content/exercises', { params }));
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
