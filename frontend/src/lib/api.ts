import type {
  ApprovalRequest,
  BrowserSession,
  BrowserSessionCapacity,
  BulkBatch,
  BulkBatchItem,
  ChangePreview,
  CompilerSummary,
  CompileSuggestion,
  ConversationDetail,
  ConversationSummary,
  ConversationTurnResponse,
  DeliveryConfigStatus,
  DeliveryRecord,
  ExecutionReplay,
  HealthResponse,
  LLMStats,
  LLMUsageLog,
  LocatorProposal,
  MatchSkillResponse,
  NotificationItem,
  RecoveryStats,
  ReportRecord,
  RevenueLeakRadarResponse,
  ScheduleRecord,
  TaskEvent,
  TaskResponse,
  TaskReview,
  TeachRecording,
  UploadRecord,
  WatcherRecord,
  Workflow,
  WorkflowVersion,
} from '../types/api';

const API_KEY_STORAGE = 'zop_api_key';
const API_BASE = ((import.meta as any).env?.VITE_API_URL || '').trim().replace(/\/+$/, '');
const apiUrl = (path: string) => (path.startsWith('http') ? path : `${API_BASE}${path}`);

export function getStoredApiKey(): string {
  return localStorage.getItem(API_KEY_STORAGE) || '';
}

export function setStoredApiKey(key: string): void {
  localStorage.setItem(API_KEY_STORAGE, key.trim());
}

export function clearStoredApiKey(): void {
  localStorage.removeItem(API_KEY_STORAGE);
}

export class ApiError extends Error {
  status: number;
  code: string;
  details?: Record<string, any>;

  constructor(message: string, status: number, code = 'api_error', details?: Record<string, any>) {
    super(message);
    this.status = status;
    this.code = code;
    this.details = details;
  }
}

async function request<T>(
  path: string,
  options: RequestInit = {},
  overrideKey?: string,
): Promise<T> {
  const apiKey = overrideKey ?? getStoredApiKey();
  const headers = new Headers(options.headers || {});
  if (apiKey) {
    headers.set('X-API-Key', apiKey);
  }
  if (!(options.body instanceof FormData) && options.body && !headers.has('Content-Type')) {
    headers.set('Content-Type', 'application/json');
  }

  const res = await fetch(apiUrl(path), { ...options, headers });
  if (!res.ok) {
    let message = `Request failed (${res.status})`;
    let code = 'api_error';
    let details: Record<string, any> | undefined;
    try {
      const data = await res.json();
      message = data.message || data.detail || message;
      code = data.error || code;
      details = data.details;
    } catch {
      // keep default message
    }
    throw new ApiError(message, res.status, code, details);
  }
  if (res.status === 204) {
    return undefined as T;
  }
  return res.json();
}

export async function downloadAuthenticatedBlob(url: string, filename: string): Promise<void> {
  const apiKey = getStoredApiKey();
  const res = await fetch(apiUrl(url), {
    headers: apiKey ? { 'X-API-Key': apiKey } : {},
  });
  if (!res.ok) {
    throw new ApiError(`Download failed (${res.status})`, res.status);
  }
  const blob = await res.blob();
  const objectUrl = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = objectUrl;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  URL.revokeObjectURL(objectUrl);
}

export async function fetchAuthenticatedImageUrl(url: string): Promise<string> {
  const apiKey = getStoredApiKey();
  const res = await fetch(apiUrl(url), {
    headers: apiKey ? { 'X-API-Key': apiKey } : {},
  });
  if (!res.ok) {
    throw new ApiError(`Image fetch failed (${res.status})`, res.status);
  }
  const blob = await res.blob();
  return URL.createObjectURL(blob);
}

export function subscribeTaskEvents(
  taskId: string,
  onEvent: (evt: TaskEvent) => void,
  onError?: (err: unknown) => void,
): () => void {
  const controller = new AbortController();
  const apiKey = getStoredApiKey();

  (async () => {
    try {
      const res = await fetch(apiUrl(`/api/v1/tasks/${taskId}/events`), {
        headers: apiKey ? { 'X-API-Key': apiKey } : {},
        signal: controller.signal,
      });
      if (!res.ok || !res.body) return;
      const reader = res.body.getReader();
      const decoder = new TextDecoder();
      let buffer = '';
      while (true) {
        const { done, value } = await reader.read();
        if (done) break;
        buffer += decoder.decode(value, { stream: true });
        const chunks = buffer.split('\n\n');
        buffer = chunks.pop() || '';
        for (const chunk of chunks) {
          const dataLine = chunk
            .split('\n')
            .find((l) => l.startsWith('data:'));
          if (!dataLine) continue;
          const raw = dataLine.slice(5).trim();
          if (!raw) continue;
          try {
            const parsed = JSON.parse(raw) as TaskEvent;
            if (parsed.event !== 'heartbeat') {
              onEvent(parsed);
            }
          } catch {
            // ignore malformed frame
          }
        }
      }
    } catch (err) {
      if (!controller.signal.aborted && onError) onError(err);
    }
  })();

  return () => controller.abort();
}

export type EnquiryFields = { customer: string; email: string; subject: string; status: 'Pending' | 'Open' | 'Resolved' };
export type EnquiryDraft = { customer: string | null; email: string | null; subject: string | null; status: string | null };

export const api = {
  cleanInstruction: (transcript: string, language?: string, target_url?: string) => request<{
    cleaned_instruction: string;
    needs_clarification: boolean;
    clarification_question: string | null;
    missing_fields: string[];
    enquiry_fields?: EnquiryDraft | null;
    defaulted_fields?: string[];
  }>('/api/v1/instructions/clean', { method: 'POST', body: JSON.stringify({ transcript, language, target_url }) }),
  routeInstruction: (body: {
    message: string;
    has_extraction: boolean;
    columns: string[];
    row_count: number;
    last_assistant_message: string;
    source_instruction: string;
    recent_turns?: string[];
    team_contacts: Array<Record<string, any>>;
  }) =>
    request<{
      action: 'browser_task' | 'send_email' | 'send_whatsapp' | 'send_telegram' | 'rank_table' | 'filter_table' | 'ask_clarification';
      recipient_name: string;
      recipient_value: string;
      subject: string;
      body: string;
      date_filter?: string;
      date_column?: string;
      column_filters?: Record<string, string>;
      rank_by: string;
      rank_direction: 'asc' | 'desc';
      rank_limit: number | null;
      reason: string;
    }>('/api/v1/instructions/route', { method: 'POST', body: JSON.stringify(body) }),
  filterTableByDate: (body: {
    columns: string[];
    rows: Record<string, any>[];
    date_filter: string;
    date_column?: string;
  }) =>
    request<{
      columns: string[];
      rows: Record<string, any>[];
      raw_row_count: number;
      deduped_row_count: number;
      date_filter_meta: Record<string, any>;
    }>('/api/v1/instructions/filter-date', { method: 'POST', body: JSON.stringify(body) }),
  filterTableRows: (body: {
    columns: string[];
    rows: Record<string, any>[];
    column_filters?: Record<string, string>;
    date_filter?: string;
    date_column?: string;
  }) =>
    request<{
      columns: string[];
      rows: Record<string, any>[];
      raw_row_count: number;
      deduped_row_count: number;
      column_filter_meta: Record<string, any>;
      date_filter_meta: Record<string, any>;
    }>('/api/v1/instructions/filter-rows', { method: 'POST', body: JSON.stringify(body) }),
  // Health & Auth
  health: () => request<HealthResponse>('/health'),
  validateKey: (key: string) => request<TaskResponse[]>('/api/v1/tasks?limit=1', {}, key),
  getDemoKey: () =>
    request<{ api_key: string; user_id: string; source: string }>(
      '/api/v1/auth/demo-key',
      { method: 'POST' },
      '',
    ),

  // Browser Sessions
  listSessions: () => request<BrowserSession[]>('/api/v1/sessions'),
  getSessionCapacity: () => request<BrowserSessionCapacity>('/api/v1/sessions/capacity'),
  createSession: (body: { name: string; headless: boolean; persistent: boolean }) =>
    request<BrowserSession>('/api/v1/sessions', { method: 'POST', body: JSON.stringify(body) }),
  closeSession: (id: string) =>
    request<BrowserSession>(`/api/v1/sessions/${id}`, { method: 'DELETE' }),

  // Tasks
  listTasks: (statusFilter?: string, limit = 50, hasExtraction?: boolean) => {
    const qs = new URLSearchParams({ limit: String(limit) });
    if (statusFilter) qs.set('status', statusFilter);
    if (hasExtraction !== undefined) qs.set('has_extraction', String(hasExtraction));
    return request<TaskResponse[]>(`/api/v1/tasks?${qs}`);
  },
  getTask: (id: string) => request<TaskResponse>(`/api/v1/tasks/${id}`),
  createTask: (body: {
    fresh_plan?: boolean;
    instruction: string;
    target_url?: string | null;
    browser_session_id?: string | null;
    execute_immediately?: boolean;
    redact_screenshots?: boolean;
    enquiry_fields?: EnquiryFields;
  }) => request<TaskResponse>('/api/v1/tasks', { method: 'POST', body: JSON.stringify(body) }),
  executeTask: (id: string) => request<TaskResponse>(`/api/v1/tasks/${id}/execute`, { method: 'POST' }),
  cancelTask: (id: string) => request<TaskResponse>(`/api/v1/tasks/${id}/cancel`, { method: 'POST' }),
  reviewTask: (id: string) => request<TaskReview>(`/api/v1/tasks/${id}/review`),

  // Takeover & Checkpoint
  pauseTakeover: (taskId: string, reason: string) =>
    request<any>(`/api/v1/tasks/${taskId}/takeover/pause`, {
      method: 'POST',
      body: JSON.stringify({ reason }),
    }),
  resumeTakeover: (taskId: string, notes?: string, expected_url_contains?: string) =>
    request<any>(`/api/v1/tasks/${taskId}/takeover/resume`, {
      method: 'POST',
      body: JSON.stringify({ notes, expected_url_contains }),
    }),
  resumeCheckpoint: (taskId: string, execute = false) =>
    request<any>(`/api/v1/tasks/${taskId}/checkpoint/resume?execute=${execute}`, {
      method: 'POST',
    }),

  // Evidence Replay & Recovery
  replayEvidence: (taskId: string) => request<ExecutionReplay>(`/api/v1/evidence/${taskId}/replay`),
  getRecoveryStats: () => request<RecoveryStats>('/api/v1/recovery/stats'),

  // Approvals & Previews
  listApprovals: (statusFilter = 'pending') =>
    request<ApprovalRequest[]>(`/api/v1/approvals${statusFilter ? `?status=${statusFilter}` : ''}`),
  approveAction: (id: string, body: { note?: string; expected_action_hash?: string }, resume = true) =>
    request<ApprovalRequest>(`/api/v1/approvals/${id}/approve?resume=${resume}`, {
      method: 'POST',
      body: JSON.stringify(body),
    }),
  rejectAction: (id: string, body: { note?: string; expected_action_hash?: string }) =>
    request<ApprovalRequest>(`/api/v1/approvals/${id}/reject`, {
      method: 'POST',
      body: JSON.stringify(body),
    }),
  listPreviews: () => request<ChangePreview[]>('/api/v1/previews'),

  // LLM Usage
  getLLMStats: () => request<LLMStats>('/api/v1/usage/llm'),
  getLLMLogs: (limit = 50) => request<LLMUsageLog[]>(`/api/v1/usage/llm/logs?limit=${limit}`),

  // Workflows
  listWorkflows: () => request<Workflow[]>('/api/v1/workflows'),
  createWorkflow: (body: Record<string, any>) =>
    request<Workflow>('/api/v1/workflows', { method: 'POST', body: JSON.stringify(body) }),
  updateWorkflow: (id: string, body: Record<string, any>) =>
    request<Workflow>(`/api/v1/workflows/${id}`, { method: 'PUT', body: JSON.stringify(body) }),
  duplicateWorkflow: (id: string) =>
    request<Workflow>(`/api/v1/workflows/${id}/duplicate`, { method: 'POST' }),
  deleteWorkflow: (id: string) =>
    request<void>(`/api/v1/workflows/${id}`, { method: 'DELETE' }),
  listWorkflowVersions: (id: string) =>
    request<WorkflowVersion[]>(`/api/v1/workflows/${id}/versions`),
  listProposals: (id: string) =>
    request<LocatorProposal[]>(`/api/v1/workflows/${id}/proposals`),
  promoteProposal: (proposalId: string) =>
    request<LocatorProposal>(`/api/v1/workflows/proposals/${proposalId}/promote`, { method: 'POST' }),
  promoteTaskToWorkflow: (taskId: string, name: string, description = '', parameterizeInputs = false) =>
    request<Workflow>(
      `/api/v1/workflows/from-task/${taskId}?name=${encodeURIComponent(name)}&description=${encodeURIComponent(description)}&parameterize_inputs=${parameterizeInputs}`,
      { method: 'POST' },
    ),
  executeWorkflow: (id: string, params: Record<string, any> = {}, allowSelfHealing = true, prepareOnly = false) =>
    request<TaskResponse>(`/api/v1/workflows/${id}/execute`, {
      method: 'POST',
      body: JSON.stringify({ params, allow_self_healing: allowSelfHealing, prepare_only: prepareOnly }),
    }),
  upgradeWorkflowToApi: (id: string) =>
    request<Workflow>(`/api/v1/workflows/${id}/upgrade-to-api`, { method: 'POST' }),
  repairWorkflowDateFilter: (id: string) =>
    request<Workflow>(`/api/v1/workflows/${id}/repair-date-filter`, { method: 'POST' }),

  // Cost-to-Zero Compiler
  getCompilerSuggestions: (minRepeats = 2, limit = 10) =>
    request<CompileSuggestion[]>(`/api/v1/compiler/suggestions?min_repeats=${minRepeats}&limit=${limit}`),
  getCompilerSummary: (minRepeats = 2) =>
    request<CompilerSummary>(`/api/v1/compiler/summary?min_repeats=${minRepeats}`),
  compileSkill: (body: { task_id: string; name?: string; upgrade_to_api?: boolean; trigger_phrases?: string[] }) =>
    request<Workflow>('/api/v1/compiler/compile', {
      method: 'POST',
      body: JSON.stringify(body),
    }),
  matchCompiledSkill: (message: string) =>
    request<MatchSkillResponse>('/api/v1/compiler/match', {
      method: 'POST',
      body: JSON.stringify({ message }),
    }),

  // Teach Mode
  listRecordings: () => request<TeachRecording[]>('/api/v1/teach/recordings'),
  startRecording: (body: { name: string; start_url?: string; browser_session_id?: string }) =>
    request<TeachRecording>('/api/v1/teach/recordings', { method: 'POST', body: JSON.stringify(body) }),
  appendRecordingEvent: (id: string, body: Record<string, any>) =>
    request<TeachRecording>(`/api/v1/teach/recordings/${id}/events`, {
      method: 'POST',
      body: JSON.stringify(body),
    }),
  pauseRecording: (id: string) =>
    request<TeachRecording>(`/api/v1/teach/recordings/${id}/pause`, { method: 'POST' }),
  resumeRecording: (id: string) =>
    request<TeachRecording>(`/api/v1/teach/recordings/${id}/resume`, { method: 'POST' }),
  stopRecording: (id: string) =>
    request<TeachRecording>(`/api/v1/teach/recordings/${id}/stop`, { method: 'POST' }),
  saveRecording: (id: string, body: { name?: string; description?: string; parameterize_inputs?: boolean }) =>
    request<Workflow>(`/api/v1/teach/recordings/${id}/save`, {
      method: 'POST',
      body: JSON.stringify(body),
    }),

  // Uploads & Bulk
  uploadSpreadsheet: (file: File, options?: { workflow_id?: string; sheet_name?: string; required_fields?: string[] }) => {
    const fd = new FormData();
    fd.append('file', file);
    if (options?.workflow_id) fd.append('workflow_id', options.workflow_id);
    if (options?.sheet_name) fd.append('sheet_name', options.sheet_name);
    if (options?.required_fields) fd.append('required_fields_json', JSON.stringify(options.required_fields));
    return request<UploadRecord>('/api/v1/uploads', { method: 'POST', body: fd });
  },
  mapUploadColumns: (id: string, body: { column_mapping: Record<string, string>; required_fields?: string[]; workflow_id?: string }) =>
    request<UploadRecord>(`/api/v1/uploads/${id}/map-columns`, {
      method: 'POST',
      body: JSON.stringify(body),
    }),
  createBatch: (body: { upload_id: string; workflow_id: string; name?: string; batch_size?: number; concurrency?: number }) =>
    request<BulkBatch>('/api/v1/bulk/batches', { method: 'POST', body: JSON.stringify(body) }),
  getBatch: (id: string) => request<BulkBatch>(`/api/v1/bulk/batches/${id}`),
  getBatchItems: (id: string) => request<BulkBatchItem[]>(`/api/v1/bulk/batches/${id}/items`),
  approveBatch: (id: string, expected_scope_hash?: string) =>
    request<BulkBatch>(`/api/v1/bulk/batches/${id}/approve`, {
      method: 'POST',
      body: JSON.stringify({ expected_scope_hash }),
    }),
  executeBatch: (id: string) => request<BulkBatch>(`/api/v1/bulk/batches/${id}/execute`, { method: 'POST' }),
  pauseBatch: (id: string) => request<BulkBatch>(`/api/v1/bulk/batches/${id}/pause`, { method: 'POST' }),
  resumeBatch: (id: string) => request<BulkBatch>(`/api/v1/bulk/batches/${id}/resume`, { method: 'POST' }),
  cancelBatch: (id: string) => request<BulkBatch>(`/api/v1/bulk/batches/${id}/cancel`, { method: 'POST' }),

  // Reports & Deliveries
  listReports: () => request<ReportRecord[]>('/api/v1/reports'),
  createReport: (body: {
    name: string;
    file_format: 'xlsx' | 'csv';
    rows: Record<string, any>[];
    columns?: string[];
    task_id?: string;
    source_url?: string;
    evidence_refs?: string[];
  }) =>
    request<ReportRecord>('/api/v1/reports', { method: 'POST', body: JSON.stringify(body) }),
  createReportFromTask: (body: { task_id: string; name: string; file_format: 'xlsx' | 'csv'; selected_columns?: string[] }) =>
    request<ReportRecord>('/api/v1/reports/from-task', { method: 'POST', body: JSON.stringify(body) }),
  listDeliveries: (channel?: string) =>
    request<DeliveryRecord[]>(`/api/v1/deliveries${channel ? `?channel=${channel}` : ''}`),
  draftDeliveryCopy: (body: { raw_title: string; recipient_name?: string; record_count?: number }) =>
    request<{ subject: string; body: string; source: string }>('/api/v1/deliveries/draft-copy', {
      method: 'POST',
      body: JSON.stringify(body),
    }),
  previewDelivery: (body: Record<string, any>) =>
    request<DeliveryRecord>('/api/v1/deliveries/preview', { method: 'POST', body: JSON.stringify(body) }),
  approveDelivery: (id: string) =>
    request<DeliveryRecord>(`/api/v1/deliveries/${id}/approve`, { method: 'POST' }),
  rejectDelivery: (id: string) =>
    request<DeliveryRecord>(`/api/v1/deliveries/${id}/reject`, { method: 'POST' }),
  sendDelivery: (id: string) =>
    request<DeliveryRecord>(`/api/v1/deliveries/${id}/send`, { method: 'POST' }),
  deliveryConfigStatus: () => request<DeliveryConfigStatus>('/api/v1/deliveries/config/status'),

  // Telegram Bot (Free direct delivery)
  telegramStatus: () => request<{ configured: boolean; has_default_chat_id: boolean }>('/api/v1/telegram/status'),
  // Revenue Leak Radar
  getRevenueLeakRadar: (staleDays = 7) =>
    request<RevenueLeakRadarResponse>(`/api/v1/radar?stale_days=${staleDays}`),
  sendTelegramMessage: (body: { text: string; chat_id?: string }) =>
    request<{ ok: boolean; message_id?: number; chat_id: string }>('/api/v1/telegram/send-message', {
      method: 'POST',
      body: JSON.stringify(body),
    }),
  sendTelegramReport: (body: { report_id: string; caption?: string; chat_id?: string }) =>
    request<{ ok: boolean; message_id?: number; chat_id: string; report_name: string }>('/api/v1/telegram/send-report', {
      method: 'POST',
      body: JSON.stringify(body),
    }),

  // Scheduler
  listSchedules: () => request<ScheduleRecord[]>('/api/v1/schedules'),
  createSchedule: (body: Record<string, any>) =>
    request<ScheduleRecord>('/api/v1/schedules', { method: 'POST', body: JSON.stringify(body) }),
  pauseSchedule: (id: string) =>
    request<ScheduleRecord>(`/api/v1/schedules/${id}/pause`, { method: 'POST' }),
  resumeSchedule: (id: string) =>
    request<ScheduleRecord>(`/api/v1/schedules/${id}/resume`, { method: 'POST' }),
  cancelSchedule: (id: string) =>
    request<void>(`/api/v1/schedules/${id}`, { method: 'DELETE' }),
  runScheduleNow: (id: string) =>
    request<{
      schedule_id: string;
      run_id: string;
      task_id: string;
      status: string;
      llm_tokens_used: number;
      savings?: any;
      error_message?: string | null;
    }>(`/api/v1/schedules/${id}/run-now`, { method: 'POST' }),
  scheduleHistory: (id: string) => request<any[]>(`/api/v1/schedules/${id}/history`),

  // Watchers & Notifications
  listWatchers: () => request<WatcherRecord[]>('/api/v1/watchers'),
  createWatcher: (body: Record<string, any>) =>
    request<WatcherRecord>('/api/v1/watchers', { method: 'POST', body: JSON.stringify(body) }),
  updateWatcher: (id: string, body: Record<string, any>) =>
    request<WatcherRecord>(`/api/v1/watchers/${id}`, { method: 'PUT', body: JSON.stringify(body) }),
  pauseWatcher: (id: string) =>
    request<WatcherRecord>(`/api/v1/watchers/${id}/pause`, { method: 'POST' }),
  resumeWatcher: (id: string) =>
    request<WatcherRecord>(`/api/v1/watchers/${id}/resume`, { method: 'POST' }),
  deleteWatcher: (id: string) =>
    request<void>(`/api/v1/watchers/${id}`, { method: 'DELETE' }),
  runWatcher: (id: string, params: Record<string, any> = {}) =>
    request<any>(`/api/v1/watchers/${id}/run`, {
      method: 'POST',
      body: JSON.stringify({ params }),
    }),
  checkWatcher: (id: string, current_rows: Record<string, any>[]) =>
    request<any>(`/api/v1/watchers/${id}/check`, {
      method: 'POST',
      body: JSON.stringify({ current_rows }),
    }),
  listNotifications: (unreadOnly = false) =>
    request<NotificationItem[]>(`/api/v1/notifications${unreadOnly ? '?unread_only=true' : ''}`),
  markNotificationRead: (id: string) =>
    request<NotificationItem>(`/api/v1/notifications/${id}/read`, { method: 'POST' }),

  // Conversations (Persistent Chat History & Memory)
  listConversations: () => request<ConversationSummary[]>('/api/v1/conversations'),
  createConversation: (title = 'New chat') =>
    request<ConversationSummary>('/api/v1/conversations', {
      method: 'POST',
      body: JSON.stringify({ title }),
    }),
  getConversation: (id: string) => request<ConversationDetail>(`/api/v1/conversations/${id}`),
  deleteConversation: (id: string) =>
    request<void>(`/api/v1/conversations/${id}`, { method: 'DELETE' }),
  sendConversationMessage: (
    conversationId: string,
    body: { content: string; target_url?: string | null; browser_session_id?: string | null; execute_immediately?: boolean },
  ) =>
    request<ConversationTurnResponse>(`/api/v1/conversations/${conversationId}/messages`, {
      method: 'POST',
      body: JSON.stringify(body),
    }),
};
