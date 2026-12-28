import { client, unwrap } from './client';

const root = '/admin/tutor/skills';

export interface Skill {
  ref: string;
  title: string;
  summary: string;
  body: string;
  subject: string | null;
  grades: [number, number];
  scenes: string[];
  keywords: string[];
  example: string;
}

export interface Release {
  version: number;
  action: 'publish' | 'rollback' | 'disable';
  source_version: number | null;
  skills: string[];
  compatible: boolean;
  approved_by: string;
  created_at: string;
}

export interface Overview {
  catalog: Skill[];
  history: Release[];
  builtin_skills: string[];
  bound: boolean;
  model_name: string | null;
  review_token: string;
}

export const loadSkills = () => unwrap<Overview>(client.get(root));
export const previewSkills = (skills: string[], scene: string, subject: string, grade: number, question: string) =>
  unwrap<{ matched: string[]; guidance: string }>(client.post(root + '/preview', {
    skills, scene, context: { subject, student_grade: grade }, question,
  }));

export const releaseSkills = (state: Overview, action: Release['action'], skills: string[], source?: number) =>
  unwrap<{ version: number }>(client.post(root + '/releases', {
    expected_version: state.history[0]?.version ?? 0, action, skills, source_version: source,
    review_token: state.review_token,
  }));
