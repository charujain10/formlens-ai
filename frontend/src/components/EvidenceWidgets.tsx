"use client";

import { useState } from "react";

import type {
  MetricCard,
  MetricDefinitionItem,
  Provenance,
  VisualChart,
  VisualTable,
} from "@/lib/api";

function getCardTone(badge?: string | null) {
  const b = badge?.toLowerCase() ?? "";
  if (b.includes("insufficient") || b.includes("confound")) {
    return {
      card: "border-amber-200/80 bg-amber-50/55",
      badge: "bg-amber-100 text-amber-800",
    };
  }
  return {
    card: "border-slate-200/80 bg-slate-50/70",
    badge: "bg-slate-200/70 text-slate-700",
  };
}

export function MetricCards({ cards }: { cards: MetricCard[] }) {
  if (!cards.length) return null;
  return (
    <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-2 lg:grid-cols-4">
      {cards.map((c, idx) => {
        const tone = getCardTone(c.badge);
        return (
          <div
            key={`${c.label}-${idx}`}
            className={`rounded-xl border px-3.5 py-2.5 transition hover:border-slate-300/80 ${tone.card}`}
          >
            <div className="flex items-center justify-between gap-2">
              <span className="truncate text-[11px] font-medium uppercase tracking-wider text-slate-500">
                {c.label}
              </span>
              {c.badge && (
                <span className={`shrink-0 rounded-full px-2 py-0.5 text-[10px] font-medium ${tone.badge}`}>
                  {c.badge}
                </span>
              )}
            </div>
            <p
              className="mt-1 truncate text-lg font-semibold tracking-tight text-slate-900 tabular-nums"
              title={c.value}
            >
              {c.value}
            </p>
            <p className="mt-0.5 truncate text-xs text-slate-500 tabular-nums" title={c.detail}>
              {c.detail}
            </p>
          </div>
        );
      })}
    </div>
  );
}

export function VisualChartBlock({ chart }: { chart: VisualChart }) {
  const denom = chart.max_value > 0 ? chart.max_value : 1;
  return (
    <div className="rounded-xl border border-slate-200/90 bg-white p-4">
      <div className="mb-3.5 flex items-start justify-between gap-3">
        <div>
          <h4 className="text-xs font-semibold uppercase tracking-wide text-slate-700">
            {chart.title}
          </h4>
          {chart.subtitle && <p className="mt-0.5 text-xs text-slate-500">{chart.subtitle}</p>}
        </div>
        <span className="shrink-0 rounded-md bg-slate-100 px-2 py-0.5 text-[10px] font-medium text-slate-600 tabular-nums">
          {chart.bars.length} items · {chart.unit}
        </span>
      </div>
      <div className="space-y-3">
        {chart.bars.map((bar, idx) => {
          const pct = Math.max(3, Math.min(100, (bar.value / denom) * 100));
          return (
            <div key={`${bar.label}-${idx}`} className="space-y-1">
              <div className="flex items-baseline justify-between gap-3 text-xs">
                <div className="flex min-w-0 items-center gap-2">
                  <span className="inline-flex h-4 w-4 shrink-0 items-center justify-center rounded-full bg-slate-100 text-[10px] font-semibold text-slate-600 tabular-nums">
                    {idx + 1}
                  </span>
                  <span className="truncate font-medium text-slate-800" title={bar.label}>
                    {bar.label}
                  </span>
                </div>
                <span className="shrink-0 font-semibold text-slate-900 tabular-nums">
                  {bar.display_value}{" "}
                  <span className="ml-0.5 rounded bg-slate-100 px-1.5 py-0.5 text-[10px] font-medium text-slate-500">
                    n={bar.n}
                  </span>
                </span>
              </div>
              <div className="h-2 w-full overflow-hidden rounded-full bg-slate-100">
                <div
                  className={`h-full rounded-full transition-all duration-300 ${
                    bar.muted
                      ? "bg-amber-300"
                      : "bg-gradient-to-r from-indigo-600 to-blue-500"
                  }`}
                  style={{ width: `${pct}%` }}
                />
              </div>
              {bar.secondary && (
                <p className="pl-6 text-[11px] text-slate-500 tabular-nums">{bar.secondary}</p>
              )}
            </div>
          );
        })}
      </div>
    </div>
  );
}

export function VisualTableBlock({ table }: { table: VisualTable }) {
  return (
    <div className="overflow-hidden rounded-xl border border-slate-200/90 bg-white">
      <div className="flex items-center justify-between border-b border-slate-100 bg-slate-50/70 px-4 py-2.5">
        <h4 className="text-xs font-semibold uppercase tracking-wide text-slate-700">
          {table.title}
        </h4>
        <span className="text-[11px] font-medium text-slate-500 tabular-nums">
          {table.rows.length} rows
        </span>
      </div>
      <div className="overflow-x-auto">
        <table className="min-w-full divide-y divide-slate-200 text-left text-xs">
          <thead className="bg-slate-50/50 text-slate-600">
            <tr>
              {table.columns.map((col, idx) => (
                <th key={idx} className="px-3.5 py-2 font-semibold whitespace-nowrap">
                  {col}
                </th>
              ))}
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-100 bg-white">
            {table.rows.map((row, ri) => (
              <tr key={ri} className="transition-colors hover:bg-slate-50/80">
                {row.map((cell, ci) => {
                  const isInsufficient = cell.toLowerCase().includes("insufficient");
                  const isNegDelta = /-\d+(\.\d+)?\s*(pp|s|%)/.test(cell);
                  return (
                    <td
                      key={ci}
                      className={`px-3.5 py-2 whitespace-nowrap tabular-nums ${
                        ci === 0 ? "font-medium text-slate-900" : "text-slate-600"
                      }`}
                    >
                      {isInsufficient ? (
                        <span className="rounded-full border border-amber-200 bg-amber-50 px-2 py-0.5 text-[11px] font-medium text-amber-800">
                          {cell}
                        </span>
                      ) : isNegDelta ? (
                        <span className="rounded-full bg-emerald-50 px-2 py-0.5 text-[11px] font-medium text-emerald-700">
                          {cell}
                        </span>
                      ) : (
                        cell
                      )}
                    </td>
                  );
                })}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}

type FooterTab = "data" | "definitions" | "scope";

export function ResponseEvidenceFooter({
  provenance,
  metricDefinitions,
  supportingTable,
}: {
  provenance: Provenance;
  metricDefinitions?: Record<string, MetricDefinitionItem>;
  supportingTable?: VisualTable | null;
}) {
  const defEntries = metricDefinitions ? Object.entries(metricDefinitions) : [];
  const defaultTab: FooterTab = supportingTable
    ? "data"
    : defEntries.length > 0
      ? "definitions"
      : "scope";

  const [open, setOpen] = useState(false);
  const [activeTab, setActiveTab] = useState<FooterTab>(defaultTab);
  const [showQueries, setShowQueries] = useState(false);

  const effectiveTab: FooterTab =
    activeTab === "data" && !supportingTable
      ? defEntries.length > 0
        ? "definitions"
        : "scope"
      : activeTab === "definitions" && defEntries.length === 0
        ? "scope"
        : activeTab;

  return (
    <div className="space-y-2 pt-0.5 text-[11px] text-slate-500">
      {provenance.caveats.length > 0 && (
        <ul className="space-y-1 rounded-lg border border-amber-200/80 bg-amber-50/70 px-3 py-2 text-[11px] text-amber-900">
          {provenance.caveats.map((cav, idx) => (
            <li key={idx}>• {cav}</li>
          ))}
        </ul>
      )}

      <div className="flex flex-wrap items-center justify-between gap-2 border-t border-slate-100 pt-2">
        <div className="flex flex-wrap items-center gap-x-2.5 gap-y-1">
          <span>{provenance.is_synthetic ? "Synthetic demo data" : "Dataset"}</span>
          {provenance.date_range?.start_date && (
            <>
              <span aria-hidden className="text-slate-300">·</span>
              <span className="tabular-nums text-slate-600">
                {provenance.date_range.start_date} to {provenance.date_range.end_date} (UTC)
              </span>
            </>
          )}
          <span aria-hidden className="text-slate-300">·</span>
          <span className="tabular-nums">Min n={provenance.min_sample_size}</span>
          {provenance.form_versions_included.length > 0 && (
            <>
              <span aria-hidden className="text-slate-300 hidden sm:inline">·</span>
              <span className="hidden sm:inline">
                Versions:{" "}
                {provenance.form_versions_included
                  .map((v) => v.replace(/^FORM-([A-Z]+)-v(\d+)$/, "$1 v$2"))
                  .join(", ")}
              </span>
            </>
          )}
        </div>

        <button
          type="button"
          onClick={() => setOpen((v) => !v)}
          aria-expanded={open}
          className={`inline-flex items-center gap-1 rounded-md px-2 py-1 text-[11px] font-medium transition ${
            open
              ? "bg-slate-200/80 text-slate-900"
              : "text-slate-600 hover:bg-slate-100 hover:text-slate-900"
          }`}
        >
          <span>Details &amp; definitions</span>
          <span className="text-[10px] text-slate-400">{open ? "▲" : "▼"}</span>
        </button>
      </div>

      {open && (
        <div className="rounded-xl border border-slate-200/90 bg-slate-50/70 p-3 text-slate-600">
          <div className="mb-2.5 flex flex-wrap items-center gap-1 border-b border-slate-200/80 pb-2">
            {supportingTable && (
              <button
                type="button"
                onClick={() => setActiveTab("data")}
                className={`rounded-md px-2.5 py-1 text-[11px] font-medium transition ${
                  effectiveTab === "data"
                    ? "bg-white text-slate-900 shadow-2xs ring-1 ring-slate-200"
                    : "text-slate-600 hover:text-slate-900"
                }`}
              >
                Supporting Data ({supportingTable.rows.length})
              </button>
            )}
            {defEntries.length > 0 && (
              <button
                type="button"
                onClick={() => setActiveTab("definitions")}
                className={`rounded-md px-2.5 py-1 text-[11px] font-medium transition ${
                  effectiveTab === "definitions"
                    ? "bg-white text-slate-900 shadow-2xs ring-1 ring-slate-200"
                    : "text-slate-600 hover:text-slate-900"
                }`}
              >
                Definitions
              </button>
            )}
            <button
              type="button"
              onClick={() => setActiveTab("scope")}
              className={`rounded-md px-2.5 py-1 text-[11px] font-medium transition ${
                effectiveTab === "scope"
                  ? "bg-white text-slate-900 shadow-2xs ring-1 ring-slate-200"
                  : "text-slate-600 hover:text-slate-900"
              }`}
            >
              Scope &amp; Audit
            </button>
          </div>

          {effectiveTab === "data" && supportingTable && (
            <VisualTableBlock table={supportingTable} />
          )}

          {effectiveTab === "definitions" && defEntries.length > 0 && (
            <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
              {defEntries.map(([key, def]) => (
                <div key={key} className="rounded-lg border border-slate-200/80 bg-white p-2.5 text-[11px]">
                  <p className="font-semibold text-slate-900">{def.name}</p>
                  <p className="mt-0.5 text-slate-600">
                    <span className="font-medium text-slate-700">Formula:</span> {def.numerator} /{" "}
                    {def.denominator}
                  </p>
                  <p className="mt-0.5 text-slate-500">{def.edge_cases}</p>
                </div>
              ))}
            </div>
          )}

          {effectiveTab === "scope" && (
            <div className="space-y-2 text-[11px] text-slate-600">
              <div className="space-y-1">
                <p>
                  • Synthetic inspection dataset covering Jun 1 – Nov 30, 2026 (UTC). Conditionally
                  hidden fields are excluded from all denominators.
                </p>
                <p>
                  • Analysis focuses strictly on form usability — never transformer electrical
                  health diagnoses or individual engineer rankings. Groups with n &lt;{" "}
                  {provenance.min_sample_size} are marked insufficient.
                </p>
              </div>
              {provenance.tools_used.length > 0 && (
                <div className="pt-1">
                  <button
                    type="button"
                    onClick={() => setShowQueries((v) => !v)}
                    className="text-[11px] font-medium text-indigo-700 hover:underline"
                  >
                    {showQueries
                      ? "Hide analysis queries"
                      : `View analysis queries (${provenance.tools_used.length})`}
                  </button>
                  {showQueries && (
                    <div className="mt-1.5 space-y-1 rounded-lg border border-slate-200 bg-white p-2 font-mono text-[10.5px] text-slate-700">
                      {provenance.tools_used.map((t, idx) => (
                        <div
                          key={idx}
                          className="truncate"
                          title={`${t.name}(${JSON.stringify(t.args)})`}
                        >
                          {t.name}({JSON.stringify(t.args)})
                        </div>
                      ))}
                    </div>
                  )}
                </div>
              )}
            </div>
          )}
        </div>
      )}
    </div>
  );
}
