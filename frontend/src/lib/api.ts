/**
 * Client for the FormLens AI FastAPI backend.
 *
 * Only the public base URL lives in the frontend. Secrets (e.g. GEMINI_API_KEY)
 * stay exclusively on the backend.
 */

export const API_BASE_URL =
  process.env.NEXT_PUBLIC_API_BASE_URL ?? "http://localhost:8000";

export class ApiError extends Error {
  status: number;

  constructor(message: string, status: number) {
    super(message);
    this.name = "ApiError";
    this.status = status;
  }
}

export type HealthResponse = {
  status: string;
  service: string;
  version: string;
  environment: string;
  timestamp: string;
};

export type ChatStatus = {
  configured: boolean;
  model: string;
};

export type MetricCard = {
  label: string;
  value: string;
  detail: string;
  badge?: string | null;
};

export type VisualBar = {
  label: string;
  value: number;
  display_value: string;
  n: number;
  secondary?: string | null;
  muted?: boolean;
};

export type VisualChart = {
  title: string;
  subtitle?: string | null;
  unit: string;
  max_value: number;
  bars: VisualBar[];
};

export type VisualTable = {
  title: string;
  columns: string[];
  rows: string[][];
};

export type ToolCallRecord = {
  name: string;
  args: Record<string, unknown>;
};

export type Provenance = {
  is_synthetic: boolean;
  date_range: {
    start_date: string | null;
    end_date: string | null;
    bounds?: string;
  } | null;
  form_versions_included: string[];
  min_sample_size: number;
  tools_used: ToolCallRecord[];
  caveats: string[];
};

export type ChatResponse = {
  session_id: string;
  model: string;
  answer: string;
  metric_cards: MetricCard[];
  chart: VisualChart | null;
  table: VisualTable | null;
  provenance: Provenance;
  follow_up_suggestions: string[];
};

export type AnalyticsFilterParams = {
  customer_id?: string | null;
  form_code?: string | null;
  form_version_id?: string | null;
  start_date?: string | null;
  end_date?: string | null;
};

export type MetricDefinitionItem = {
  name: string;
  numerator: string;
  denominator: string;
  unit: string;
  population: string;
  time_attribution: string;
  min_sample_size: number;
  edge_cases: string;
};

export type FormVersionMeta = {
  form_version_id: string;
  form_id: string;
  version_number: number;
  effective_from: string;
  effective_to: string | null;
  change_summary: string | null;
};

export type FormMeta = {
  form_id: string;
  form_code: string;
  name: string;
  category: string;
  description: string | null;
  versions: FormVersionMeta[];
};

export type CustomerMeta = {
  customer_id: string;
  name: string;
  segment: string;
  region: string;
  onboarded_on: string;
};

export type MetadataResponse = {
  dataset: {
    is_synthetic: boolean;
    generator_version: string | null;
    random_seed: string | null;
    coverage_start: string | null;
    coverage_end: string | null;
  };
  customers: CustomerMeta[];
  forms: FormMeta[];
  min_sample_size: number;
  metric_definitions: Record<string, MetricDefinitionItem>;
  boundary_notice: string;
};

export type RateBlock = {
  numerator: number;
  denominator: number;
  rate: number;
  ci_95: [number, number];
};

export type FormSummaryItem = {
  form_code: string;
  form_name: string;
  form_versions: string[];
  submissions_n: number;
  submitted_n: number;
  abandoned_n: number;
  completion_rate: number;
  completion: RateBlock;
  abandonment_rate: number;
  abandonment: RateBlock;
  median_form_duration_ms: number | null;
  median_duration_per_field_ms: number | null;
  median_applicable_fields: number;
  correction_rate: number;
  validation_error_rate: number;
  skip_rate: number;
  friction_score: number | null;
  rank: number | null;
  insufficient_data: boolean;
  signal_percentiles: Record<string, number> | null;
};

export type FormAnalyticsResponse = {
  meta: {
    date_range: { start_date: string | null; end_date: string | null };
    form_versions_included: string[];
    min_sample_size: number;
  };
  total_submissions: number;
  friction_summary: {
    is_relative: boolean;
    note: string;
    eligible_count: number;
    insufficient_count: number;
  };
  forms: FormSummaryItem[];
};

export type TopFrictionField = {
  rank: number;
  form_code: string;
  field_key: string;
  field_label: string;
  field_type: string;
  page_key: string;
  friction_score: number;
  top_quartile_signals: number;
  time_index: number;
  signal_percentiles: Record<string, number>;
  primary_drivers: { signal: string; percentile: number }[];
  underlying_metrics: {
    applicable_n: number;
    viewed_n: number;
    attempted_n: number;
    completed_n: number;
    hidden_n: number;
    undetermined_n: number;
    median_duration_ms: number | null;
    median_duration_seconds: number | null;
    correction_rate: number;
    correction_ci_95: [number, number];
    validation_error_rate: number;
    validation_error_ci_95: [number, number];
    top_error_code: string | null;
    skip_rate: number;
    skip_ci_95: [number, number];
    exit_rate: number;
    exit_ci_95: [number, number];
  };
  caveat: string | null;
};

export type TopFrictionResponse = {
  total_fields?: number;
  top_fields: TopFrictionField[];
  form_ranking: FormSummaryItem[];
  excluded_insufficient_data: {
    count: number;
    fields: { form_code: string; field_key: string; applicable_n: number }[];
  };
};

export type VersionComparisonResponse = {
  form_code: string;
  form_name: string;
  comparison_available: boolean;
  reason?: string;
  version_a?: FormVersionMeta;
  version_b?: FormVersionMeta;
  form_summary?: {
    submissions_n_a: number;
    submissions_n_b: number;
    insufficient_data: boolean;
    abandonment: { version_a: RateBlock; version_b: RateBlock; delta: number };
    pooled_validation_error: { version_a: RateBlock; version_b: RateBlock; delta: number };
    pooled_correction: { version_a: RateBlock; version_b: RateBlock; delta: number };
    pooled_skip: { version_a: RateBlock; version_b: RateBlock; delta: number };
    median_form_duration_ms_a: number | null;
    median_form_duration_ms_b: number | null;
  };
  shared_field_deltas?: {
    field_key: string;
    field_label_b: string;
    applicable_n_a: number;
    applicable_n_b: number;
    insufficient_data: boolean;
    validation_error: { version_a: RateBlock; version_b: RateBlock; delta: number };
    correction: { version_a: RateBlock; version_b: RateBlock; delta: number };
    median_duration_delta_ms: number | null;
  }[];
  added_fields?: { field_key: string; field_label: string; applicable_n: number }[];
  confounding_checks?: {
    causation_caveat: string;
  };
};

export type CustomerComparisonResponse = {
  stratify_by: string;
  customers: {
    customer_id: string;
    customer_name: string;
    segment: string;
    region: string;
    transformer_count: number;
    submissions_n: number;
    submitted_n: number;
    abandoned_n: number;
    insufficient_data: boolean;
    abandonment_rate: number;
    abandonment: RateBlock;
    asset_mix_standardized_abandonment_rate: number | null;
    pooled_validation_error: RateBlock;
    pooled_correction: RateBlock;
    asset_mix: Record<string, Record<string, number>>;
  }[];
  stratified_comparison: {
    stratum: string;
    pooled_weight: number;
    total_submissions: number;
    customers: {
      customer_id: string;
      customer_name: string;
      submissions_n: number;
      abandoned_n: number;
      insufficient_data: boolean;
      abandonment_rate: number;
      abandonment: RateBlock;
    }[];
  }[];
  confounding_assessment: {
    stratify_by: string;
    confounding_detected: boolean;
    summary: string;
    excluded_insufficient_data: { customer_id: string; submissions_n: number }[];
  };
};

export type DropoffAnalysisResponse = {
  summary: {
    total_submissions: number;
    abandoned_submissions: number;
    insufficient_data: boolean;
    abandonment: RateBlock;
    abandon_reason_breakdown: Record<string, number>;
    median_progress_at_abandonment: number | null;
    undetermined_field_instances_n: number;
  };
  by_stage: {
    form_code: string;
    page_key: string;
    page_order: number;
    reached_n: number;
    exit_count: number;
    abandonment_share: number;
    stage_exit_rate: number;
    insufficient_data: boolean;
  }[];
  by_field: {
    form_code: string;
    field_key: string;
    field_label: string;
    page_key: string;
    field_type: string;
    viewed_n: number;
    exit_count: number;
    abandonment_share: number;
    exit_rate: number;
    exit: RateBlock;
    insufficient_data: boolean;
  }[];
};

export type RecommendationItem = {
  priority_rank: number;
  id: string;
  category: string;
  title: string;
  scope: Record<string, unknown>;
  observation: string;
  hypothesis: string;
  recommended_action: string;
  evidence: Record<string, unknown>;
  impact_score: number;
};

export type RecommendationsResponse = {
  total_submissions: number;
  insufficient_data: boolean;
  limitation?: string;
  recommendations: RecommendationItem[];
};

function buildQuery(
  filters: AnalyticsFilterParams,
  extra?: Record<string, string | number | undefined | null>
): string {
  const qs = new URLSearchParams();
  const merged = { ...filters, ...(extra ?? {}) };
  for (const [k, v] of Object.entries(merged)) {
    if (v !== undefined && v !== null && String(v).trim() !== "") {
      qs.set(k, String(v));
    }
  }
  const s = qs.toString();
  return s ? `?${s}` : "";
}

async function parseError(res: Response, fallback: string): Promise<ApiError> {
  try {
    const data = (await res.json()) as { detail?: string };
    return new ApiError(data.detail || fallback, res.status);
  } catch {
    return new ApiError(fallback, res.status);
  }
}

async function getJson<T>(path: string, signal?: AbortSignal): Promise<T> {
  const res = await fetch(`${API_BASE_URL}${path}`, { signal, cache: "no-store" });
  if (!res.ok) {
    throw await parseError(res, `Request failed with HTTP ${res.status}`);
  }
  return (await res.json()) as T;
}

export function fetchHealth(signal?: AbortSignal): Promise<HealthResponse> {
  return getJson<HealthResponse>("/health", signal);
}

export function fetchChatStatus(signal?: AbortSignal): Promise<ChatStatus> {
  return getJson<ChatStatus>("/api/chat/status", signal);
}

export function fetchMetadata(signal?: AbortSignal): Promise<MetadataResponse> {
  return getJson<MetadataResponse>("/api/analytics/metadata", signal);
}

export function fetchFormAnalytics(
  filters: AnalyticsFilterParams,
  signal?: AbortSignal
): Promise<FormAnalyticsResponse> {
  return getJson<FormAnalyticsResponse>(`/api/analytics/forms${buildQuery(filters)}`, signal);
}

export function fetchTopFriction(
  filters: AnalyticsFilterParams,
  limit = 6,
  signal?: AbortSignal
): Promise<TopFrictionResponse> {
  return getJson<TopFrictionResponse>(
    `/api/analytics/friction${buildQuery(filters, { limit })}`,
    signal
  );
}

export function fetchVersionComparison(
  formCode: string,
  customerId?: string | null,
  signal?: AbortSignal
): Promise<VersionComparisonResponse> {
  return getJson<VersionComparisonResponse>(
    `/api/analytics/versions${buildQuery({}, { form_code: formCode, customer_id: customerId })}`,
    signal
  );
}

export function fetchCustomerComparison(
  filters: AnalyticsFilterParams,
  stratifyBy = "tap_changer_type",
  signal?: AbortSignal
): Promise<CustomerComparisonResponse> {
  return getJson<CustomerComparisonResponse>(
    `/api/analytics/customers${buildQuery(filters, { stratify_by: stratifyBy })}`,
    signal
  );
}

export function fetchDropoffAnalysis(
  filters: AnalyticsFilterParams,
  signal?: AbortSignal
): Promise<DropoffAnalysisResponse> {
  return getJson<DropoffAnalysisResponse>(
    `/api/analytics/dropoffs${buildQuery(filters)}`,
    signal
  );
}

export function fetchRecommendations(
  filters: AnalyticsFilterParams,
  limit = 5,
  signal?: AbortSignal
): Promise<RecommendationsResponse> {
  return getJson<RecommendationsResponse>(
    `/api/analytics/recommendations${buildQuery(filters, { limit })}`,
    signal
  );
}

export async function sendChatMessage(
  message: string,
  sessionId?: string | null,
  signal?: AbortSignal
): Promise<ChatResponse> {
  const res = await fetch(`${API_BASE_URL}/api/chat`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      message,
      ...(sessionId ? { session_id: sessionId } : {}),
    }),
    signal,
  });
  if (!res.ok) {
    throw await parseError(res, `Chat request failed with HTTP ${res.status}`);
  }
  return (await res.json()) as ChatResponse;
}

export async function clearChatSession(sessionId: string): Promise<void> {
  await fetch(`${API_BASE_URL}/api/chat/${encodeURIComponent(sessionId)}`, {
    method: "DELETE",
  }).catch(() => undefined);
}
