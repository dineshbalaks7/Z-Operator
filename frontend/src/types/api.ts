export interface HealthResponse {
  status: string;
  app_name: string;
  version: string;
  llm_provider: string;
  llm_model: string;
  timestamp: string;
}

export interface BrowserSession {
  id: string;
  user_id: string;
  name: string;
  headless: boolean;
  persistent: boolean;
  current_url: string | null;
  status: string;
  is_live?: boolean;
  runtime_state?: 'live' | 'stale' | 'closed';
  created_at: string;
  updated_at: string;
}

export interface BrowserSessionCapacity {
  max_sessions: number;
  total_live_sessions: number;
  own_live_sessions: number;
  other_live_sessions: number;
  available_slots: number;
  persisted_active_count: number;
  stale_active_count: number;
  closed_count: number;
  total_persisted_count: number;
}

export interface LLMUsageSummary {
  calls_used: number;
  max_calls: number;
  tokens_used: number;
  max_tokens: number;
  cache_hits: number;
  provider: string;
  model: string;
}

export interface TaskResponse {
  id: string;
  user_id: string;
  browser_session_id: string | null;
  instruction: string;
  target_url: string | null;
  status: string;
  current_node: string | null;
  intent_json: Record<string, any> | null;
  plan_json: Record<string, any> | null;
  verification_json: Record<string, any> | null;
  clarification_question: string | null;
  error_message: string | null;
  llm_usage: LLMUsageSummary;
  excel_download_url: string | null;
  created_at: string;
  started_at: string | null;
  completed_at: string | null;
  updated_at: string;
}

export interface ActionLog {
  id: string;
  step_index: number;
  action_type: string;
  target: string | null;
  parameters_json: Record<string, any> | null;
  risk_level: string;
  status: string;
  result_json: Record<string, any> | null;
  error_message: string | null;
  duration_ms: number | null;
  created_at: string;
}

export interface ApprovalRequest {
  id: string;
  task_id: string;
  step_index: number;
  action_type: string;
  risk_level: string;
  reason: string;
  proposed_action_json: Record<string, any>;
  action_hash: string;
  status: string;
  decided_by: string | null;
  decision_note: string | null;
  expires_at: string;
  decided_at: string | null;
  created_at: string;
}

export interface ExtractionResult {
  id: string;
  task_id: string;
  source_url: string;
  columns_json: string[];
  rows_json: Record<string, any>[];
  raw_row_count: number;
  deduped_row_count: number;
  expected_row_count: number | null;
  count_verified: boolean;
  duplicates_removed: number;
  excel_available: boolean;
  excel_download_url: string | null;
  metadata_json: Record<string, any> | null;
  extracted_at: string;
}

export interface ScreenshotEvidence {
  id: string;
  task_id: string;
  label: string;
  source_url: string | null;
  redacted: boolean;
  download_url: string | null;
  created_at: string;
}

export interface LLMUsageLog {
  id: string;
  task_id: string | null;
  operation: string;
  provider: string;
  model: string;
  reasoning_effort: string | null;
  prompt_tokens: number;
  completion_tokens: number;
  total_tokens: number;
  latency_ms: number;
  cache_hit: boolean;
  attempt_number: number;
  status: string;
  error_message: string | null;
  created_at: string;
}

export interface TaskReview {
  task: TaskResponse;
  actions: ActionLog[];
  approvals: ApprovalRequest[];
  extractions: ExtractionResult[];
  screenshots: ScreenshotEvidence[];
  llm_logs: LLMUsageLog[];
}

export interface LLMStats {
  total_calls: number;
  successful_calls: number;
  failed_calls: number;
  rate_limited_calls: number;
  cache_hits: number;
  total_prompt_tokens: number;
  total_completion_tokens: number;
  total_tokens: number;
  tokens_saved_by_cache: number;
  provider: string;
  model: string;
}

export interface WorkflowParameterDef {
  name: string;
  description: string;
  required: boolean;
  default: any;
  param_type: 'string' | 'number' | 'boolean' | 'select';
}

export interface WorkflowActionStep {
  step_index: number;
  action_type: string;
  description: string;
  target: string | null;
  fallback_locators: string[];
  role?: string | null;
  accessible_name?: string | null;
  label?: string | null;
  placeholder?: string | null;
  attributes?: Record<string, string>;
  value: any;
  parameters?: Record<string, any>;
  risk_level: string;
  requires_approval: boolean;
  has_side_effect?: boolean;
}

export interface SavingsInfo {
  mode: 'zcrm_direct_api' | 'browser_replay' | string;
  deterministic: boolean;
  actual_llm_calls: number;
  actual_tokens: number;
  actual_duration_ms: number;
  baseline_llm_calls: number;
  baseline_tokens: number;
  baseline_duration_ms: number;
  baseline_source: 'observed' | 'hybrid' | 'estimated' | string;
  calls_saved: number;
  tokens_saved: number;
  usd_saved: number;
  usd_rate_per_1k_tokens: number;
  duration_saved_ms: number;
  skill_id?: string | null;
  skill_name?: string | null;
  label: string;
}

export interface CompilerInfo {
  compiled: boolean;
  mode: 'zcrm_direct_api' | 'browser_replay' | string;
  prompt_fingerprint: string | null;
  canonical_prompt: string | null;
  upgraded_from_browser: boolean;
  can_upgrade_to_api: boolean;
  upgrade_entity: string | null;
  missing_date_filter?: string | null;
  baseline_tokens: number;
  baseline_duration_ms: number;
  baseline_source: string;
  estimated_tokens_saved_per_run: number;
  estimated_usd_saved_per_run: number;
  estimated_duration_saved_ms_per_run: number;
  total_calls_saved: number;
  total_tokens_saved: number;
  total_usd_saved: number;
  total_duration_saved_ms: number;
}

export interface CompileSuggestion {
  prompt_fingerprint: string;
  canonical_prompt: string;
  suggested_name: string;
  source_task_id: string;
  existing_workflow_id: string | null;
  repeat_count: number;
  verified_count: number;
  last_run_at: string | null;
  target_mode: 'zcrm_direct_api' | 'browser_replay' | string;
  upgraded_from_browser: boolean;
  can_upgrade_to_api: boolean;
  entity: string | null;
  baseline_llm_calls: number;
  baseline_tokens: number;
  baseline_duration_ms: number;
  baseline_source: string;
  estimated_usd_saved_per_run: number;
  estimated_duration_saved_ms_per_run: number;
  savings_preview_label: string;
}

export interface CompilerSummary {
  compiled_skill_count: number;
  direct_api_skill_count: number;
  upgradeable_workflow_count: number;
  pending_suggestion_count: number;
  total_zero_llm_runs: number;
  total_calls_saved: number;
  total_tokens_saved: number;
  total_usd_saved: number;
  total_duration_saved_ms: number;
  suggestions: CompileSuggestion[];
  usd_rate_per_1k_tokens: number;
}

export interface MatchSkillResponse {
  matched: boolean;
  workflow: Workflow | null;
  mode: string | null;
  savings_preview: CompilerInfo | null;
}

export interface Workflow {
  id: string;
  user_id: string;
  name: string;
  description: string;
  allowed_domains_json: string[];
  parameters_schema_json: WorkflowParameterDef[];
  actions_json: WorkflowActionStep[];
  preconditions_json: Record<string, any>;
  postconditions_json: Record<string, any>;
  risk_level: string;
  version: number;
  source_task_id: string | null;
  source_recording_id: string | null;
  total_runs: number;
  successful_runs: number;
  failed_runs: number;
  zero_llm_runs: number;
  avg_duration_ms: number;
  last_run_at: string | null;
  created_at: string;
  updated_at: string;
  compiler?: CompilerInfo | null;
}

export interface WorkflowVersion {
  id: string;
  workflow_id: string;
  version: number;
  change_note: string;
  snapshot_json: Record<string, any>;
  created_by: string;
  created_at: string;
}

export interface LocatorProposal {
  id: string;
  workflow_id: string;
  task_id: string | null;
  step_index: number;
  original_locator: string;
  proposed_locator: string;
  recovery_layer: string;
  confidence: number;
  used_llm: boolean;
  status: string;
  created_at: string;
  promoted_at: string | null;
}

export interface TeachRecording {
  id: string;
  user_id: string;
  browser_session_id: string | null;
  name: string;
  start_url: string | null;
  status: string;
  raw_events_json: Record<string, any>[];
  converted_actions_json: Record<string, any>[];
  redacted_count: number;
  saved_workflow_id: string | null;
  created_at: string;
  updated_at: string;
}

export interface ChangePreview {
  id: string;
  task_id: string | null;
  step_index: number;
  target_application: string;
  target_page: string;
  proposed_operation: string;
  target_record: string | null;
  existing_values_json: Record<string, any>;
  proposed_values_json: Record<string, any>;
  risk_level: string;
  consequences_json: string[];
  manual_review_required: boolean;
  action_hash: string;
  state_hash: string;
  status: string;
  approval_id: string | null;
  created_at: string;
}

export interface EvidenceTimelineEntry {
  id: string;
  task_id: string;
  step_index: number;
  event_type: string;
  source_url: string | null;
  action_performed: string;
  before_screenshot_id: string | null;
  after_screenshot_id: string | null;
  before_screenshot_url: string | null;
  after_screenshot_url: string | null;
  verification_json: Record<string, any> | null;
  extraction_ref_id: string | null;
  recovery_attempt_id: string | null;
  approval_id: string | null;
  details_json: Record<string, any>;
  created_at: string;
}

export interface ExecutionReplay {
  task_id: string;
  mode: 'historical_replay';
  re_executed: boolean;
  status: string;
  timeline: EvidenceTimelineEntry[];
}

export interface RecoveryStats {
  total_attempts: number;
  succeeded: number;
  failed: number;
  ambiguous_blocked: number;
  llm_assisted: number;
  deterministic_recovered: number;
  by_layer: Record<string, number>;
  promoted_proposals: number;
}

export interface UploadRecord {
  id: string;
  original_filename: string;
  safe_filename: string;
  file_format: string;
  size_bytes: number;
  sheet_names_json: string[];
  selected_sheet: string | null;
  columns_json: string[];
  column_mapping_json: Record<string, string>;
  valid_count: number;
  invalid_count: number;
  duplicate_count: number;
  empty_rows_skipped: number;
  total_rows: number;
  preview_valid: Record<string, any>[];
  invalid_rows_json: Record<string, any>[];
  duplicate_rows_json: Record<string, any>[];
  created_at: string;
}

export interface BulkBatch {
  id: string;
  upload_id: string;
  workflow_id: string;
  workflow_version: number;
  name: string;
  status: string;
  batch_size: number;
  concurrency: number;
  scope_hash: string;
  approval_status: string;
  total_records: number;
  succeeded_count: number;
  failed_count: number;
  skipped_count: number;
  unconfirmed_count: number;
  llm_calls_used: number;
  report_id: string | null;
  report_download_url: string | null;
  created_at: string;
  updated_at: string;
}

export interface BulkBatchItem {
  row_number: number;
  status: string;
  task_id: string | null;
  error_message: string | null;
  duration_ms: number | null;
  params?: Record<string, any>;
}

export interface ReportRecord {
  id: string;
  task_id: string | null;
  batch_id: string | null;
  name: string;
  file_format: string;
  source_url: string | null;
  record_count: number;
  summary_json: Record<string, any>;
  columns_json: string[];
  download_url: string;
  created_at: string;
}

export interface DeliveryRecord {
  id: string;
  channel: string;
  recipients_json: string[];
  cc_json: string[];
  bcc_json: string[];
  subject: string | null;
  body_preview: string;
  report_id: string | null;
  approval_status: string;
  approval_ref: string | null;
  status: string;
  retry_attempts: number;
  provider_response_id: string | null;
  transport_mode: string;
  failure_reason: string | null;
  delivered_at: string | null;
  created_at: string;
}

export interface DeliveryConfigStatus {
  email: {
    transport: string;
    smtp_configured: boolean;
    from_address: string;
  };
  whatsapp: {
    transport: string;
    official_api_configured: boolean;
    requires_approved_template?: boolean;
    limitation?: string;
  };
}

export interface ScheduleRecord {
  id: string;
  workflow_id: string;
  workflow_version: number;
  name: string;
  schedule_type: string;
  timezone: string;
  status: string;
  is_running: boolean;
  next_run_at: string | null;
  last_run_at: string | null;
  created_at: string;
}

export interface WatcherRecord {
  id: string;
  name: string;
  target_url: string;
  workflow_id: string | null;
  key_field: string;
  watch_fields_json: string[];
  ignore_fields_json: string[];
  threshold_count_delta: number;
  status: string;
  last_snapshot_hash: string | null;
  last_checked_at: string | null;
  created_at: string;
}

export interface NotificationItem {
  id: string;
  category: string;
  severity: string;
  title: string;
  message: string;
  related_task_id: string | null;
  related_entity_id: string | null;
  is_read: boolean;
  metadata_json: Record<string, any>;
  created_at: string;
}

export interface TaskEvent {
  event: string;
  task_id: string;
  timestamp: string;
  data: Record<string, any>;
}

export interface ConversationSummary {
  id: string;
  title: string;
  message_count: number;
  created_at: string;
  updated_at: string;
}

export interface ConversationMessage {
  id: string;
  conversation_id: string;
  role: 'user' | 'assistant';
  content: string;
  task_id: string | null;
  task: TaskResponse | null;
  created_at: string;
}

export interface ConversationDetail {
  id: string;
  title: string;
  created_at: string;
  updated_at: string;
  messages: ConversationMessage[];
}

export interface ConversationTurnResponse {
  conversation: ConversationSummary;
  user_message: ConversationMessage;
  assistant_message: ConversationMessage;
  task: TaskResponse;
}

export interface RadarFindingSample {
  label: string;
  detail: string;
}

export interface RadarFinding {
  id: string;
  title: string;
  severity: 'critical' | 'warning' | 'info';
  count: number;
  amount_at_risk: number;
  summary: string;
  suggested_prompt: string;
  samples: RadarFindingSample[];
}

export interface RevenueLeakRadarResponse {
  configured: boolean;
  message?: string;
  generated_at: string;
  stale_days: number;
  total_amount_at_risk: number;
  total_alerts: number;
  finding_count: number;
  findings: RadarFinding[];
}
