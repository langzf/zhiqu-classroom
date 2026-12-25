import type { ApiResponse } from '@zhiqu/shared';
import { client, unwrap } from './client';

export interface MemoryItem {
  id: string;
  subject: string;
  key: string;
  value: string;
  version: number;
  expires_at: string;
  source?: 'chat' | 'settings';
}

export interface Candidate extends Omit<MemoryItem, 'version'> {
  conversation_id: string;
}

export interface MemoryState {
  available: boolean;
  enabled: boolean;
  suggestions: boolean;
  extract_available: boolean;
  candidates: Candidate[];
  processing?: string[];
  epoch: number;
  subjects: Record<string, string>;
  fields: Record<string, { label: string; days: number; options: Record<string, string> }>;
  items: MemoryItem[];
}

export async function getChatSubjects() {
  return unwrap(await client.get<ApiResponse<Record<string, string>>>('/app/tutor/memory/subjects'));
}

export async function memoryRequest(method = 'GET', suffix = '', data?: object) {
  const response = await client.request<ApiResponse<MemoryState>>({
    method, url: '/app/tutor/memory' + suffix, data,
  });
  const state = unwrap(response);
  return state.available ? state : null;
}
