"use client";

import type { AnalyticsFilterParams, MetadataResponse } from "@/lib/api";

type Props = {
  metadata: MetadataResponse | null;
  filters: AnalyticsFilterParams;
  onChange: (next: AnalyticsFilterParams) => void;
  onReset: () => void;
  onClose?: () => void;
};

export function countActiveFilters(filters: AnalyticsFilterParams): number {
  return Object.values(filters).filter(
    (v) => v !== undefined && v !== null && String(v).trim() !== ""
  ).length;
}

export function ActiveFilterPills({
  metadata,
  filters,
  onChange,
  onReset,
}: Omit<Props, "onClose">) {
  const pills: Array<{ key: keyof AnalyticsFilterParams; label: string }> = [];

  if (filters.customer_id) {
    const cust = metadata?.customers.find((c) => c.customer_id === filters.customer_id);
    const shortName = cust ? cust.name.replace(" (Synthetic)", "") : filters.customer_id;
    pills.push({ key: "customer_id", label: `Customer: ${shortName}` });
  }
  if (filters.form_code) {
    pills.push({ key: "form_code", label: `Form: ${filters.form_code}` });
  }
  if (filters.form_version_id) {
    pills.push({ key: "form_version_id", label: `Version: ${filters.form_version_id}` });
  }
  if (filters.start_date) {
    pills.push({ key: "start_date", label: `From: ${filters.start_date}` });
  }
  if (filters.end_date) {
    pills.push({ key: "end_date", label: `To: ${filters.end_date}` });
  }

  if (pills.length === 0) return null;

  function removeFilter(key: keyof AnalyticsFilterParams) {
    if (key === "form_code") {
      onChange({ ...filters, form_code: undefined, form_version_id: undefined });
      return;
    }
    onChange({ ...filters, [key]: undefined });
  }

  return (
    <div className="mb-2 flex flex-wrap items-center gap-1.5">
      <span className="text-[11px] font-medium text-slate-400">Scope:</span>
      {pills.map((pill) => (
        <span
          key={pill.key}
          className="inline-flex items-center gap-1 rounded-full border border-indigo-200/80 bg-indigo-50/70 px-2.5 py-0.5 text-[11px] font-medium text-indigo-800"
        >
          <span>{pill.label}</span>
          <button
            type="button"
            onClick={() => removeFilter(pill.key)}
            aria-label={`Remove ${pill.label} filter`}
            className="ml-0.5 rounded-full px-1 text-indigo-500 transition hover:bg-indigo-100 hover:text-indigo-900"
          >
            ×
          </button>
        </span>
      ))}
      <button
        type="button"
        onClick={onReset}
        className="ml-1 text-[11px] font-medium text-slate-500 transition hover:text-slate-800"
      >
        Clear all
      </button>
    </div>
  );
}

export function FilterBar({ metadata, filters, onChange, onReset, onClose }: Props) {
  const customers = metadata?.customers ?? [];
  const forms = metadata?.forms ?? [];
  const coverageStart = metadata?.dataset.coverage_start ?? "2026-06-01";
  const coverageEnd = metadata?.dataset.coverage_end ?? "2026-11-30";

  const selectedForm = forms.find((f) => f.form_code === filters.form_code);
  const availableVersions = selectedForm
    ? selectedForm.versions
    : forms.flatMap((f) => f.versions);

  const dateInvalid =
    Boolean(filters.start_date && filters.end_date) &&
    String(filters.start_date) > String(filters.end_date);

  const activeCount = countActiveFilters(filters);

  function handleFormChange(nextForm: string) {
    const code = nextForm || undefined;
    const targetForm = forms.find((f) => f.form_code === code);
    const keepVersion =
      filters.form_version_id &&
      (!targetForm ||
        targetForm.versions.some((v) => v.form_version_id === filters.form_version_id));
    onChange({
      ...filters,
      form_code: code,
      form_version_id: keepVersion ? filters.form_version_id : undefined,
    });
  }

  return (
    <div className="border-b border-slate-200/90 bg-white px-4 py-3 shadow-xs sm:px-6">
      <div className="mx-auto max-w-4xl">
        <div className="mb-2 flex items-center justify-between">
          <p className="text-xs font-medium text-slate-700">
            Scope conversations and data explorer to a specific customer, form, version, or UTC
            window
          </p>
          <div className="flex items-center gap-2">
            {activeCount > 0 && (
              <button
                type="button"
                onClick={onReset}
                className="rounded-md px-2 py-1 text-[11px] font-medium text-indigo-700 transition hover:bg-indigo-50"
              >
                Reset ({activeCount})
              </button>
            )}
            {onClose && (
              <button
                type="button"
                onClick={onClose}
                className="rounded-md border border-slate-200 bg-slate-50 px-2.5 py-1 text-[11px] font-medium text-slate-700 transition hover:bg-slate-100"
              >
                Done
              </button>
            )}
          </div>
        </div>

        <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-2 lg:grid-cols-5">
          <div>
            <label
              htmlFor="filter-customer"
              className="mb-1 block text-[11px] font-medium text-slate-500"
            >
              Customer
            </label>
            <select
              id="filter-customer"
              value={filters.customer_id ?? ""}
              onChange={(e) =>
                onChange({ ...filters, customer_id: e.target.value || undefined })
              }
              className="h-9 w-full rounded-lg border border-slate-200 bg-slate-50/70 px-2.5 text-xs font-medium text-slate-800 transition focus:border-indigo-500 focus:bg-white focus:outline-none"
            >
              <option value="">All Customers (4)</option>
              {customers.map((c) => (
                <option key={c.customer_id} value={c.customer_id}>
                  {c.customer_id} · {c.name.replace(" (Synthetic)", "")}
                </option>
              ))}
            </select>
          </div>

          <div>
            <label
              htmlFor="filter-form"
              className="mb-1 block text-[11px] font-medium text-slate-500"
            >
              Inspection Form
            </label>
            <select
              id="filter-form"
              value={filters.form_code ?? ""}
              onChange={(e) => handleFormChange(e.target.value)}
              className="h-9 w-full rounded-lg border border-slate-200 bg-slate-50/70 px-2.5 text-xs font-medium text-slate-800 transition focus:border-indigo-500 focus:bg-white focus:outline-none"
            >
              <option value="">All Forms (5)</option>
              {forms.map((f) => (
                <option key={f.form_code} value={f.form_code}>
                  {f.form_code} — {f.name}
                </option>
              ))}
            </select>
          </div>

          <div>
            <label
              htmlFor="filter-version"
              className="mb-1 block text-[11px] font-medium text-slate-500"
            >
              Form Version
            </label>
            <select
              id="filter-version"
              value={filters.form_version_id ?? ""}
              onChange={(e) =>
                onChange({ ...filters, form_version_id: e.target.value || undefined })
              }
              className="h-9 w-full rounded-lg border border-slate-200 bg-slate-50/70 px-2.5 text-xs font-medium text-slate-800 transition focus:border-indigo-500 focus:bg-white focus:outline-none"
            >
              <option value="">All Versions</option>
              {availableVersions.map((v) => (
                <option key={v.form_version_id} value={v.form_version_id}>
                  {v.form_version_id} (from {v.effective_from})
                </option>
              ))}
            </select>
          </div>

          <div>
            <label
              htmlFor="filter-start"
              className="mb-1 block text-[11px] font-medium text-slate-500"
            >
              From (UTC)
            </label>
            <input
              id="filter-start"
              type="date"
              value={filters.start_date ?? coverageStart}
              min={coverageStart}
              max={coverageEnd}
              onChange={(e) =>
                onChange({
                  ...filters,
                  start_date:
                    e.target.value && e.target.value !== coverageStart
                      ? e.target.value
                      : undefined,
                })
              }
              className={`h-9 w-full rounded-lg border bg-slate-50/70 px-2.5 text-xs font-medium text-slate-800 tabular-nums transition focus:bg-white focus:outline-none ${
                dateInvalid
                  ? "border-rose-400 focus:border-rose-500"
                  : "border-slate-200 focus:border-indigo-500"
              }`}
            />
          </div>

          <div>
            <label
              htmlFor="filter-end"
              className="mb-1 block text-[11px] font-medium text-slate-500"
            >
              To (UTC)
            </label>
            <input
              id="filter-end"
              type="date"
              value={filters.end_date ?? coverageEnd}
              min={coverageStart}
              max={coverageEnd}
              onChange={(e) =>
                onChange({
                  ...filters,
                  end_date:
                    e.target.value && e.target.value !== coverageEnd
                      ? e.target.value
                      : undefined,
                })
              }
              className={`h-9 w-full rounded-lg border bg-slate-50/70 px-2.5 text-xs font-medium text-slate-800 tabular-nums transition focus:bg-white focus:outline-none ${
                dateInvalid
                  ? "border-rose-400 focus:border-rose-500"
                  : "border-slate-200 focus:border-indigo-500"
              }`}
            />
          </div>
        </div>

        {dateInvalid && (
          <p className="mt-2 text-xs font-medium text-rose-600">
            Start date cannot be after end date. Adjust the UTC date range to query analytics.
          </p>
        )}
      </div>
    </div>
  );
}
