import type { ApiResponse, VoiceProfile, VoiceSetting } from '@zhiqu/shared';
import { client, unwrap } from './client';

export function listVoiceProfiles() {
  return client.get<ApiResponse<VoiceProfile[]>>('/app/voice/profiles').then(unwrap);
}

export function getVoiceSetting() {
  return client.get<ApiResponse<VoiceSetting>>('/app/voice/settings').then(unwrap);
}

export function updateVoiceSetting(data: { voice_profile_id?: string | null; auto_play: boolean }) {
  return client.patch<ApiResponse<VoiceSetting>>('/app/voice/settings', data).then(unwrap);
}

export async function transcribeAudio(file: Blob, signal?: AbortSignal): Promise<{ text: string }> {
  const form = new FormData();
  const type = file.type.split(';')[0].trim().toLowerCase();
  const ext = type === 'audio/mp4' ? 'm4a' : type.split('/')[1] || 'webm';
  form.append('file', file, `recording.${ext}`);
  const res = await client.post<ApiResponse<{ text: string }>>('/app/voice/stt', form, {
    signal,
    timeout: 120_000,
  });
  return unwrap(res);
}

export async function synthesizeSpeech(text: string, voiceProfileId?: string | null): Promise<Blob> {
  const res = await client.post('/app/voice/tts', {
    text,
    voice_profile_id: voiceProfileId || null,
  }, {
    responseType: 'blob',
    timeout: 120_000,
  });
  return res.data as Blob;
}
