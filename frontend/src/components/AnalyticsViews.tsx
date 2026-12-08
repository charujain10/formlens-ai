"use client";

import { useEffect, useState } from "react";

import {
  MetricCards,
  VisualChartBlock,
  VisualTableBlock,
} from "@/components/EvidenceWidgets";
import {
  fetchCustomerComparison,
  fetchDropoffAnalysis,
  fetchVersionComparison,
  type AnalyticsFilterParams,
  type CustomerComparisonResponse,
  type DropoffAnalysisResponse,
  type FormAnalyticsResponse,
  type MetadataResponse,
  type RecommendationsResponse,
  type TopFrictionResponse,
  type VersionComparisonResponse,
} from "@/lib/api";

function pct(v: number | null | undefined): string {
  if (v === null || v === undefined) return "—";
  return `${(v * 100).toFixed(1)}%`;
}

function exactRate(b: { numerator?: number; denominator?: number; rate?: number } | null | undefined): number | null {
  if (!b) return null;
  if (typeof b.denominator === "number" && b.denominator > 0 && typeof b.numerator === "number") {
    return b.numerator / b.denominator;
  }
  return typeof b.rate === "number" ? b.rate : null;
}

function pctBlock(b: { numerator?: number; denominator?: number; rate?: number } | null | undefined): string {
  return pct(exactRate(b));
}

function deltaPp(
  d:
    | {
        version_a?: { numerator?: number; denominator?: number; rate?: number };
        version_b?: { numerator?: number; denominator?: number; rate?: number };
        delta?: number;
      }
    | null
    | undefined
): string {
  if (!d) return "—";
  const ra = exactRate(d.version_a);
  const rb = exactRate(d.version_b);
  const diff = ra !== null && rb !== null ? rb - ra : typeof d.delta === "number" ? d.delta : null;
  if (diff === null) return "—";
  const pp = diff * 100;
  return `${pp >= 0 ? "+" : ""}${pp.toFixed(1)} pp`;
}

function sec(ms: number | null | undefined): string {
  if (ms === null || ms === undefined) return "—";
  const totalSec = ms / 1000;
  if (totalSec < 60) {
    return `${totalSec.toFixed(1)} s`;
  }
  const rounded = Math.round(totalSec);
  if (rounded < 3600) {
    const mins = Math.floor(rounded / 60);
    const secs = rounded % 60;
    return `${mins} min ${String(secs).padStart(2, "0")} s`;
  }
  const hrs = Math.floor(rounded / 3600);
  const mins = Math.floor((rounded % 3600) / 60);
  return `${hrs} h ${String(mins).padStart(2, "0")} min`;
}

function EmptySliceNotice({ onReset }: { onReset?: () => void }) {
  return (
    <div className="rounded-2xl border border-slate-200 bg-white p-8 text-center shadow-2xs">
      <p className="text-sm font-semibold text-slate-900">
        No inspection sessions match these filters
      </p>
      <p className="mt-1 text-xs text-slate-500">
        Try widening the UTC date range or clearing customer/form filters.
      </p>
      {onReset && (
        <button
          type="button"
          onClick={onReset}
          className="mt-4 rounded-lg bg-indigo-600 px-3.5 py-1.5 text-xs font-semibold text-white hover:bg-indigo-700"
        >
          Reset Filters
        </button>
      )}
    </div>
  );
}

export function FormsAndVersionsView({
  filters,
  formAnalytics,
  topFriction,
  loading,
  onAskAssistant,
  onResetFilters,
}: {
  filters: AnalyticsFilterParams;
  formAnalytics: FormAnalyticsResponse | null;
  topFriction: TopFrictionResponse | null;
  loading: boolean;
  onAskAssistant: (prompt: string) => void;
  onResetFilters: () => void;
}) {
  const [wrVersionData, setWrVersionData] = useState<VersionComparisonResponse | null>(null);
  const versionTarget = filters.form_code ?? "WR";

  useEffect(() => {
    const controller = new AbortController();
    fetchVersionComparison(versionTarget, filters.customer_id, controller.signal)
      .then(setWrVersionData)
      .catch(() => setWrVersionData(null));
    return () => controller.abort();
  }, [versionTarget, filters.customer_id]);

  if (loading && !formAnalytics) {
    return (
      <div className="space-y-4">
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-4">
          {[0, 1, 2, 3].map((i) => (
            <div key={i} className="h-24 animate-pulse rounded-xl bg-white" />
          ))}
        </div>
        <div className="h-64 animate-pulse rounded-xl bg-white" />
      </div>
    );
  }

  if (!formAnalytics || formAnalytics.total_submissions === 0) {
    return <EmptySliceNotice onReset={onResetFilters} />;
  }

  const forms = formAnalytics.forms;
  const totalSubs = formAnalytics.total_submissions;
  const totalSubmitted = forms.reduce((acc, f) => acc + f.submitted_n, 0);
  const totalAbandoned = forms.reduce((acc, f) => acc + f.abandoned_n, 0);
  const eligibleTop = forms.find((f) => !f.insufficient_data);

  const cards = [
    {
      label: "Submissions",
      value: totalSubs.toLocaleString(),
      detail: `${forms.length} form type${forms.length === 1 ? "" : "s"} in slice`,
    },
    {
      label: "Completion Rate",
      value: pct(totalSubmitted / Math.max(1, totalSubs)),
      detail: `${totalSubmitted.toLocaleString()} / ${totalSubs.toLocaleString()} submitted`,
    },
    {
      label: "Abandonment Rate",
      value: pct(totalAbandoned / Math.max(1, totalSubs)),
      detail: `${totalAbandoned.toLocaleString()} incomplete sessions`,
    },
    {
      label: "Top Friction Form",
      value: eligibleTop ? eligibleTop.form_code : "Insufficient n",
      detail: eligibleTop
        ? `Relative score ${eligibleTop.friction_score?.toFixed(1)}/100 (n=${eligibleTop.submissions_n})`
        : "Below min sample size n=30",
      badge: eligibleTop ? "Relative #1" : "Insufficient",
    },
  ];

  const chart = {
    title: "Form Abandonment Rate by Form (%)",
    subtitle:
      "Sorted by composite friction rank; muted bars denote slices below min sample size (n = 30).",
    unit: "%",
    max_value: Math.max(20, ...forms.map((f) => Math.ceil(f.abandonment_rate * 100 + 4))),
    bars: forms.map((f) => ({
      label: `${f.form_code} · ${f.form_name}`,
      value: Number((f.abandonment_rate * 100).toFixed(2)),
      display_value: pct(f.abandonment_rate),
      n: f.submissions_n,
      secondary: `Val. Error ${pct(f.validation_error_rate)} · Correction ${pct(f.correction_rate)} · Skip ${pct(f.skip_rate)}`,
      muted: f.insufficient_data,
    })),
  };

  const fieldsTable = topFriction?.top_fields.length
    ? {
        title: "Ranked Top Friction Fields (All Eligible Meet n >= 30)",
        columns: ["Rank", "Form", "Field", "App. (n)", "Median", "Error", "Corr.", "Skip", "Exit", "Score"],
        rows: topFriction.top_fields.map((tf) => [
          `#${tf.rank}`,
          tf.form_code,
          tf.field_key,
          String(tf.underlying_metrics.applicable_n),
          sec(tf.underlying_metrics.median_duration_ms),
          pct(tf.underlying_metrics.validation_error_rate),
          pct(tf.underlying_metrics.correction_rate),
          pct(tf.underlying_metrics.skip_rate),
          pct(tf.underlying_metrics.exit_rate),
          tf.friction_score.toFixed(1),
        ]),
      }
    : null;

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <h2 className="text-sm font-semibold text-slate-900">
            Forms, Field Friction & Version History
          </h2>
          <p className="text-xs text-slate-500">
            Deterministic calculations from analytics.db (hidden & undetermined fields excluded).
          </p>
        </div>
        <button
          type="button"
          onClick={() =>
            onAskAssistant(
              filters.form_code
                ? `Why are engineers experiencing friction on ${filters.form_code}?`
                : "Which inspection form has the highest friction?"
            )
          }
          className="rounded-lg border border-indigo-200 bg-indigo-50 px-3 py-1.5 text-xs font-semibold text-indigo-700 hover:bg-indigo-100"
        >
          Ask Assistant about Forms
        </button>
      </div>

      <MetricCards cards={cards} />
      <VisualChartBlock chart={chart} />
      {fieldsTable && <VisualTableBlock table={fieldsTable} />}

      {wrVersionData && (
        <section className="rounded-2xl border border-slate-200 bg-white p-4 shadow-2xs">
          <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-100 pb-3">
            <div>
              <h3 className="text-xs font-semibold uppercase tracking-wide text-slate-800">
                Form Version Comparison — {wrVersionData.form_code} ({wrVersionData.form_name})
              </h3>
              <p className="mt-0.5 text-xs text-slate-500">
                {wrVersionData.comparison_available
                  ? `${wrVersionData.version_a?.form_version_id} vs ${wrVersionData.version_b?.form_version_id} (effective ${wrVersionData.version_b?.effective_from})`
                  : wrVersionData.reason}
              </p>
            </div>
            {wrVersionData.comparison_available && (
              <button
                type="button"
                onClick={() => onAskAssistant(`Compare ${wrVersionData.form_code} v1 and v2.`)}
                className="rounded-lg border border-slate-200 bg-slate-50 px-2.5 py-1 text-xs font-medium text-slate-700 hover:bg-slate-100"
              >
                Explain in Chat
              </button>
            )}
          </div>

          {wrVersionData.comparison_available && wrVersionData.form_summary && (
            <div className="mt-3 space-y-3">
              <VisualTableBlock
                table={{
                  title: "Version Summary Metrics",
                  columns: ["Metric", "v1", "v2", "Delta"],
                  rows: [
                    [
                      "Submissions (n)",
                      String(wrVersionData.form_summary.submissions_n_a),
                      String(wrVersionData.form_summary.submissions_n_b),
                      `${wrVersionData.form_summary.submissions_n_b - wrVersionData.form_summary.submissions_n_a >= 0 ? "+" : ""}${wrVersionData.form_summary.submissions_n_b - wrVersionData.form_summary.submissions_n_a}`,
                    ],
                    [
                      "Abandonment Rate",
                      pctBlock(wrVersionData.form_summary.abandonment.version_a),
                      pctBlock(wrVersionData.form_summary.abandonment.version_b),
                      deltaPp(wrVersionData.form_summary.abandonment),
                    ],
                    [
                      "Pooled Validation Error",
                      pctBlock(wrVersionData.form_summary.pooled_validation_error.version_a),
                      pctBlock(wrVersionData.form_summary.pooled_validation_error.version_b),
                      deltaPp(wrVersionData.form_summary.pooled_validation_error),
                    ],
                    [
                      "Pooled Correction Rate",
                      pctBlock(wrVersionData.form_summary.pooled_correction.version_a),
                      pctBlock(wrVersionData.form_summary.pooled_correction.version_b),
                      deltaPp(wrVersionData.form_summary.pooled_correction),
                    ],
                  ],
                }}
              />
              {wrVersionData.confounding_checks?.causation_caveat && (
                <p className="rounded-lg border border-amber-200/80 bg-amber-50/70 px-3 py-2 text-xs text-amber-900">
                  {wrVersionData.confounding_checks.causation_caveat}
                </p>
              )}
            </div>
          )}
        </section>
      )}
    </div>
  );
}

export function CustomersView({
  filters,
  onAskAssistant,
}: {
  filters: AnalyticsFilterParams;
  onAskAssistant: (prompt: string) => void;
}) {
  const [stratifyBy, setStratifyBy] = useState("tap_changer_type");
  const reqKey = JSON.stringify({ filters, stratifyBy });
  const [state, setState] = useState<{
    key: string;
    data: CustomerComparisonResponse | null;
    err: string | null;
  }>({ key: "", data: null, err: null });

  useEffect(() => {
    const controller = new AbortController();
    fetchCustomerComparison(filters, stratifyBy, controller.signal)
      .then((res) => {
        setState({ key: reqKey, data: res, err: null });
      })
      .catch((e: unknown) => {
        if (controller.signal.aborted) return;
        setState({
          key: reqKey,
          data: null,
          err: e instanceof Error ? e.message : "Failed to load customer comparison",
        });
      });
    return () => controller.abort();
  }, [filters, stratifyBy, reqKey]);

  const loading = state.key !== reqKey;
  const data = state.data;
  const err = state.err;

  if (loading && !data) {
    return <div className="h-64 animate-pulse rounded-2xl bg-white" />;
  }
  if (err) {
    return (
      <div className="rounded-xl border border-rose-200 bg-rose-50 p-4 text-xs text-rose-800">
        {err}
      </div>
    );
  }
  if (!data || data.customers.every((c) => c.submissions_n === 0)) {
    return <EmptySliceNotice />;
  }

  const maxRate = Math.max(20, ...data.customers.map((c) => Math.ceil(c.abandonment_rate * 100 + 4)));

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h2 className="text-sm font-semibold text-slate-900">
            Customer Comparison & Asset-Mix Adjustment
          </h2>
          <p className="text-xs text-slate-500">
            Accounts for transformer configuration differences before comparing customer usability.
          </p>
        </div>

        <div className="flex items-center gap-2">
          <label htmlFor="stratify-select" className="text-xs font-medium text-slate-600">
            Stratify by:
          </label>
          <select
            id="stratify-select"
            value={stratifyBy}
            onChange={(e) => setStratifyBy(e.target.value)}
            className="h-8 rounded-lg border border-slate-200 bg-white px-2.5 text-xs font-medium text-slate-800 focus:border-indigo-500 focus:outline-none"
          >
            <option value="tap_changer_type">Tap Changer Type</option>
            <option value="transformer_class">Transformer Class</option>
            <option value="winding_count">Winding Count</option>
            <option value="phases">Phases</option>
            <option value="preservation_system">Preservation System</option>
          </select>
          <button
            type="button"
            onClick={() =>
              onAskAssistant(
                `Compare usability across customers${filters.form_code ? ` for ${filters.form_code}` : ""} accounting for asset mix.`
              )
            }
            className="rounded-lg border border-indigo-200 bg-indigo-50 px-3 py-1.5 text-xs font-semibold text-indigo-700 hover:bg-indigo-100"
          >
            Ask Assistant
          </button>
        </div>
      </div>

      {data.confounding_assessment.confounding_detected && (
        <div className="rounded-2xl border border-amber-200 bg-amber-50/80 p-4 text-xs leading-relaxed text-amber-950">
          <p className="font-semibold">Asset-Mix Confounding Detected ({data.stratify_by})</p>
          <p className="mt-1">{data.confounding_assessment.summary}</p>
        </div>
      )}

      <VisualChartBlock
        chart={{
          title: "Customer Raw Abandonment Rate (%)",
          subtitle: `Stratified by ${data.stratify_by}; standardized rates adjust for asset mix. Muted bars have n < 30.`,
          unit: "%",
          max_value: maxRate,
          bars: data.customers.map((c) => ({
            label: `${c.customer_id} · ${c.customer_name.replace(" (Synthetic)", "")}`,
            value: Number((c.abandonment_rate * 100).toFixed(2)),
            display_value: pct(c.abandonment_rate),
            n: c.submissions_n,
            secondary: c.insufficient_data
              ? `Insufficient sample size (n=${c.submissions_n} < 30)`
              : `Standardized: ${pct(c.asset_mix_standardized_abandonment_rate)} · Val. Error: ${pct(c.pooled_validation_error.rate)}`,
            muted: c.insufficient_data,
          })),
        }}
      />

      <VisualTableBlock
        table={{
          title: "Customer Breakdown & Standardization",
          columns: ["Customer", "Segment", "n", "Raw Abandon", "Standardized", "Val. Error", "Status"],
          rows: data.customers.map((c) => [
            `${c.customer_id} · ${c.customer_name.replace(" (Synthetic)", "")}`,
            c.segment.replace("_", " "),
            String(c.submissions_n),
            pct(c.abandonment_rate),
            pct(c.asset_mix_standardized_abandonment_rate),
            pct(c.pooled_validation_error.rate),
            c.insufficient_data ? "Insufficient (<30)" : "Eligible",
          ]),
        }}
      />
    </div>
  );
}

export function DropoffsAndRecsView({
  filters,
  recommendations,
  onAskAssistant,
}: {
  filters: AnalyticsFilterParams;
  recommendations: RecommendationsResponse | null;
  onAskAssistant: (prompt: string) => void;
}) {
  const reqKey = JSON.stringify(filters);
  const [state, setState] = useState<{
    key: string;
    data: DropoffAnalysisResponse | null;
  }>({ key: "", data: null });

  useEffect(() => {
    const controller = new AbortController();
    fetchDropoffAnalysis(filters, controller.signal)
      .then((res) => {
        setState({ key: reqKey, data: res });
      })
      .catch(() => {
        if (!controller.signal.aborted) {
          setState((prev) => ({ key: reqKey, data: prev.data }));
        }
      });
    return () => controller.abort();
  }, [filters, reqKey]);

  const loading = state.key !== reqKey;
  const dropoffs = state.data;

  if (loading && !dropoffs) {
    return <div className="h-64 animate-pulse rounded-2xl bg-white" />;
  }
  if (!dropoffs || dropoffs.summary.total_submissions === 0) {
    return <EmptySliceNotice />;
  }

  const s = dropoffs.summary;
  const topF = dropoffs.by_field[0];
  const cards = [
    {
      label: "Abandoned Sessions",
      value: `${s.abandoned_submissions} / ${s.total_submissions}`,
      detail: `Rate ${pct(s.abandonment.rate)} (CI ${pct(s.abandonment.ci_95[0])}–${pct(s.abandonment.ci_95[1])})`,
    },
    {
      label: "Top Last-Interacted Field",
      value: topF ? `${topF.form_code} · ${topF.field_key}` : "None",
      detail: topF ? `${topF.exit_count} exits (${pctBlock(topF.exit)} of viewers; not necessarily cause)` : "No exits",
    },
    {
      label: "Median Progress",
      value: pct(s.median_progress_at_abandonment),
      detail: "Completed / applicable fields at exit",
    },
    {
      label: "Undetermined Fields",
      value: String(s.undetermined_field_instances_n),
      detail: "Excluded from all rate denominators",
    },
  ];

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <h2 className="text-sm font-semibold text-slate-900">
            Drop-off Hotspots & Prioritised Recommendations
          </h2>
          <p className="text-xs text-slate-500">
            Observations are strictly separated from hypotheses and grounded in observed telemetry.
          </p>
        </div>
        <button
          type="button"
          onClick={() => onAskAssistant("What are the top three improvements to prioritise?")}
          className="rounded-lg border border-indigo-200 bg-indigo-50 px-3 py-1.5 text-xs font-semibold text-indigo-700 hover:bg-indigo-100"
        >
          Discuss Priorities in Chat
        </button>
      </div>

      <MetricCards cards={cards} />

      {dropoffs.by_field.length > 0 && (
        <VisualTableBlock
          table={{
            title: "Drop-off Hotspots by Last-Interacted Field",
            columns: ["Form", "Field", "Stage", "Viewed (n)", "Exits", "Share", "Last-Interacted Exit Rate"],
            rows: dropoffs.by_field.slice(0, 8).map((f) => [
              f.form_code,
              f.field_key,
              f.page_key,
              String(f.viewed_n),
              String(f.exit_count),
              pct(f.abandonment_share),
              pctBlock(f.exit),
            ]),
          }}
        />
      )}

      <section className="space-y-3">
        <h3 className="text-xs font-semibold uppercase tracking-wider text-slate-600">
          Evidence-Backed Recommendations
        </h3>

        {recommendations?.insufficient_data ? (
          <div className="rounded-2xl border border-amber-200 bg-amber-50/80 p-4 text-xs text-amber-950">
            <p className="font-semibold">Insufficient Sample Size (n = {recommendations.total_submissions})</p>
            <p className="mt-1">{recommendations.limitation}</p>
          </div>
        ) : (
          <div className="space-y-3">
            {(recommendations?.recommendations ?? []).map((rec) => (
              <article
                key={rec.id}
                className="rounded-2xl border border-slate-200 bg-white p-4 shadow-2xs"
              >
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex items-center gap-2">
                    <span className="inline-flex h-6 w-6 items-center justify-center rounded-full bg-indigo-600 text-xs font-bold text-white tabular-nums">
                      {rec.priority_rank}
                    </span>
                    <h4 className="text-sm font-semibold text-slate-900">{rec.title}</h4>
                  </div>
                  <span className="rounded-full bg-slate-100 px-2.5 py-0.5 text-[11px] font-medium text-slate-700">
                    {rec.category.replace("_", " ")}
                  </span>
                </div>

                <div className="mt-3 grid grid-cols-1 gap-3 text-xs leading-relaxed md:grid-cols-3">
                  <div className="rounded-xl bg-slate-50 p-3">
                    <p className="font-semibold uppercase tracking-wide text-slate-500">
                      Observation
                    </p>
                    <p className="mt-1 text-slate-700">{rec.observation}</p>
                  </div>
                  <div className="rounded-xl bg-amber-50/50 p-3">
                    <p className="font-semibold uppercase tracking-wide text-amber-800">
                      Hypothesis
                    </p>
                    <p className="mt-1 text-slate-700">{rec.hypothesis}</p>
                  </div>
                  <div className="rounded-xl bg-indigo-50/50 p-3">
                    <p className="font-semibold uppercase tracking-wide text-indigo-800">
                      Recommended Action
                    </p>
                    <p className="mt-1 text-slate-800">{rec.recommended_action}</p>
                  </div>
                </div>
              </article>
            ))}
          </div>
        )}
      </section>
    </div>
  );
}

export function MetricDefinitionsModal({
  metadata,
  onClose,
}: {
  metadata: MetadataResponse | null;
  onClose: () => void;
}) {
  if (!metadata) return null;
  const defs = Object.entries(metadata.metric_definitions);
  return (
    <div
      role="dialog"
      aria-modal="true"
      aria-label="Metric Definitions"
      className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/50 p-4 backdrop-blur-xs"
    >
      <div className="max-h-[85vh] w-full max-w-3xl overflow-y-auto rounded-2xl border border-slate-200 bg-white p-6 shadow-xl">
        <div className="flex items-start justify-between gap-4 border-b border-slate-100 pb-3">
          <div>
            <h2 className="text-base font-semibold text-slate-900">
              Formal Metric Definitions & Guardrails
            </h2>
            <p className="mt-0.5 text-xs text-slate-500">
              Minimum sample size: n = {metadata.min_sample_size} · All hidden & undetermined fields
              excluded from denominators.
            </p>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="rounded-lg border border-slate-200 px-2.5 py-1 text-xs font-medium text-slate-600 hover:bg-slate-50"
          >
            Close
          </button>
        </div>

        <div className="mt-4 space-y-3">
          {defs.map(([k, d]) => (
            <div key={k} className="rounded-xl border border-slate-200 bg-slate-50/70 p-3.5 text-xs">
              <div className="flex items-center justify-between gap-2">
                <h3 className="font-semibold text-slate-900">{d.name}</h3>
                <span className="rounded bg-white px-2 py-0.5 text-[10px] font-medium text-slate-600">
                  {d.unit}
                </span>
              </div>
              <p className="mt-1.5 text-slate-700">
                <strong className="font-medium">Numerator:</strong> {d.numerator}
              </p>
              <p className="mt-0.5 text-slate-700">
                <strong className="font-medium">Denominator:</strong> {d.denominator}
              </p>
              <p className="mt-0.5 text-slate-600">
                <strong className="font-medium">Edge Cases:</strong> {d.edge_cases}
              </p>
            </div>
          ))}
        </div>
      </div>
    </div>
  );
}
