import { client, unwrap } from './client';

// ── Types ──

export interface ModelProvider {
  id: string;
  name: string;
  provider_type: string;
  base_url: string | null;
  api_key_masked: string;
  extra_config: Record<string, unknown> | null;
  is_active: boolean;
  sort_order: number;
  created_at: string;
  updated_at: string;
}

export interface ChatOptions {
  api_protocol: 'chat_completions' | 'responses';
  stream_enabled: boolean;
  timeout_seconds: number;
  max_retries: number;
}

export interface ModelConfig extends ChatOptions {
  id: string;
  provider_id: string;
  model_name: string;
  display_name: string;
  capabilities: string[];
  default_params: Record<string, unknown>;
  is_active: boolean;
  sort_order: number;
  created_at: string;
  updated_at: string;
}

export interface ModelConfigDetail extends ModelConfig {
  provider: ModelProvider | null;
}

export interface SceneModelBinding {
  id: string;
  scene_key: string;
  scene_label: string | null;
  model_config_id: string;
  param_overrides: Record<string, unknown>;
  is_active: boolean;
  created_at: string;
  updated_at: string;
}

// ── Providers ──

export function listProviders(params: { page?: number; size?: number } = {}) {
  return unwrap(client.get('/admin/model-config/providers', { params })) as Promise<{ items: ModelProvider[]; total: number }>;
}

export function getProvider(id: string) {
  return unwrap(client.get(`/admin/model-config/providers/${id}`)) as Promise<ModelProvider>;
}

export function createProvider(data: {
  name: string;
  provider_type: string;
  base_url?: string;
  api_key: string;
  extra_config?: Record<string, unknown>;
  is_active?: boolean;
  sort_order?: number;
}) {
  return unwrap(client.post('/admin/model-config/providers', data)) as Promise<ModelProvider>;
}

export function updateProvider(id: string, data: Partial<{
  name: string;
  provider_type: string;
  base_url: string;
  api_key: string;
  extra_config: Record<string, unknown>;
  is_active: boolean;
  sort_order: number;
}>) {
  return unwrap(client.put(`/admin/model-config/providers/${id}`, data)) as Promise<ModelProvider>;
}

export function deleteProvider(id: string) {
  return client.delete(`/admin/model-config/providers/${id}`);
}

// ── Model Configs ──

export function listModelConfigs(params: { provider_id?: string; page?: number; size?: number } = {}) {
  return unwrap(client.get('/admin/model-config/configs', { params })) as Promise<{ items: ModelConfig[]; total: number }>;
}

export function getModelConfig(id: string) {
  return unwrap(client.get(`/admin/model-config/configs/${id}`)) as Promise<ModelConfigDetail>;
}

export function testModelConfig(config: ModelConfig) {
  return unwrap<{ model: string; api_protocol: string; duration_ms: number }>(
    client.post(`/admin/model-config/configs/${config.id}/test`, {}, {
      timeout: (config.timeout_seconds + 5) * (config.max_retries + 1) * 1000,
    }),
  );
}

export type ToolProbeCase = 'single' | 'parallel' | 'error';

export interface ToolReadiness {
  ready: boolean;
  checks: Partial<Record<ToolProbeCase, {
    valid: boolean; passed: boolean; checked_at: string; duration_ms: number; reason?: string;
  }>>;
}

export function getToolReadiness(id: string) {
  return unwrap<ToolReadiness>(client.get(`/admin/model-config/configs/${id}/test-tools`));
}

export function testModelTools(id: string, scenario: ToolProbeCase) {
  return unwrap<ToolReadiness & { passed: boolean; reason?: string; duration_ms: number; model: string;
    api_protocol: string; stream: boolean }>(
    client.post(`/admin/model-config/configs/${id}/test-tools`, {}, {
      params: { case: scenario }, timeout: 90000,
    }),
  );
}

export function createModelConfig(data: Partial<ChatOptions> & {
  provider_id: string;
  model_name: string;
  display_name: string;
  capabilities?: string[];
  default_params?: Record<string, unknown>;
  is_active?: boolean;
  sort_order?: number;
}) {
  return unwrap(client.post('/admin/model-config/configs', data)) as Promise<ModelConfig>;
}

export function updateModelConfig(id: string, data: Partial<ChatOptions & {
  provider_id: string;
  model_name: string;
  display_name: string;
  capabilities: string[];
  default_params: Record<string, unknown>;
  is_active: boolean;
  sort_order: number;
}>) {
  return unwrap(client.put(`/admin/model-config/configs/${id}`, data)) as Promise<ModelConfig>;
}

export function deleteModelConfig(id: string) {
  return client.delete(`/admin/model-config/configs/${id}`);
}

// ── Scene Bindings ──

export function listSceneBindings(params: { page?: number; size?: number } = {}) {
  return unwrap(client.get('/admin/model-config/bindings', { params })) as Promise<{ items: SceneModelBinding[]; total: number }>;
}

export function createSceneBinding(data: {
  scene_key: string;
  scene_label?: string;
  model_config_id: string;
  param_overrides?: Record<string, unknown>;
  is_active?: boolean;
}) {
  return unwrap(client.post('/admin/model-config/bindings', data)) as Promise<SceneModelBinding>;
}

export function updateSceneBinding(sceneKey: string, data: Partial<{
  scene_label: string;
  model_config_id: string;
  param_overrides: Record<string, unknown>;
  is_active: boolean;
}>) {
  return unwrap(client.put(`/admin/model-config/bindings/${sceneKey}`, data)) as Promise<SceneModelBinding>;
}

export function deleteSceneBinding(sceneKey: string) {
  return client.delete(`/admin/model-config/bindings/${sceneKey}`);
}
