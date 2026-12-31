import { client, unwrap } from './client';
import type { Board } from '@zhiqu/shared/lesson-board';

export interface Point {
  id: string; title: string; chapter_id: string; chapter: string; page?: number;
  manual: boolean; visible: boolean; state: string; published: string | null; latest: string | null;
}
export interface Job {
  id?: string; state?: string; skipped?: number; entries?: Record<string, { state: string; reason?: string }>;
}
export interface Catalog { points: Point[]; job: Job }
interface Row { count: number; direction: 'left' | 'right'; marked: number }
export interface Lesson {
  goal: string; summary: string;
  steps: { title: string; text: string; speech: string; row?: Row | null; board?: Board | null }[];
  quiz: { question: string; options: string[]; feedback: string[]; correct: number; row?: Row | null };
}
export interface Version {
  id: string; state: string; created_at: string; manual: boolean; lesson: Lesson;
  stale: boolean; evidence: string; audio?: string; model?: string;
}
export interface Details {
  versions: Version[]; title: string; source?: string; tags?: { evidence?: string };
}
const batch = (id: string) => '/admin/content/textbooks/' + id + '/lessons';
const detail = (id: string) => '/admin/content/knowledge-points/' + id + '/lessons';
export const catalog = (book: string) => unwrap<Catalog>(client.get(batch(book)));
export const history = (id: string) => unwrap<Details>(client.get(detail(id)));
export const start = (id: string, point_ids: string[], regenerate: boolean, request_id: string) =>
  unwrap<Job>(client.post(batch(id), { point_ids, regenerate, request_id }));
export const control = (id: string, jobId: string, action: string) =>
  unwrap<Job>(client.post(batch(id) + '/' + jobId + '/' + action));
export const update = (id: string, action: string, versions: Version[], value: {
  version?: string; lesson?: Lesson; evidence?: string;
}) => unwrap(client.post(detail(id) + '/' + action, {
  ...value, expected_latest: versions[0]?.id, expected_published: versions.find(v => v.state === 'published')?.id,
}));
