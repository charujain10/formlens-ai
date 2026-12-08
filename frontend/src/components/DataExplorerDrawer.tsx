"use client";

import { useEffect, useState } from "react";

import {
  CustomersView,
  DropoffsAndRecsView,
  FormsAndVersionsView,
} from "@/components/AnalyticsViews";
import {
  fetchFormAnalytics,
  fetchRecommendations,
  fetchTopFriction,
  type AnalyticsFilterParams,
  type FormAnalyticsResponse,
  type RecommendationsResponse,
  type TopFrictionResponse,
} from "@/lib/api";

export type ExplorerTab = "forms" | "customers" | "dropoffs";

type Props = {
  open: boolean;
  onClose: () => void;
  filters: AnalyticsFilterParams;
  onResetFilters: () => void;
  onAskAssistant: (prompt: string) => void;
};

export function DataExplorerDrawer({
  open,
  onClose,
  filters,
  onResetFilters,
  onAskAssistant,
}: Props) {
  const [tab, setTab] = useState<ExplorerTab>("forms");

  const dateInvalid =
    Boolean(filters.start_date && filters.end_date) &&
    String(filters.start_date) > String(filters.end_date);

  const reqKey = open && !dateInvalid ? JSON.stringify(filters) : "idle";

  const [state, setState] = useState<{
    key: string;
    formAnalytics: FormAnalyticsResponse | null;
    topFriction: TopFrictionResponse | null;
    recommendations: RecommendationsResponse | null;
    error: string | null;
  }>({
    key: "idle",
    formAnalytics: null,
    topFriction: null,
    recommendations: null,
    error: null,
  });

  useEffect(() => {
    if (!open || dateInvalid) return;
    const controller = new AbortController();
    Promise.all([
      fetchFormAnalytics(filters, controller.signal),
      fetchTopFriction(filters, 6, controller.signal),
      fetchRecommendations(filters, 6, controller.signal),
    ])
      .then(([fa, tf, rec]) => {
        setState({
          key: reqKey,
          formAnalytics: fa,
          topFriction: tf,
          recommendations: rec,
          error: null,
        });
      })
      .catch((err: unknown) => {
        if (controller.signal.aborted) return;
        setState({
          key: reqKey,
          formAnalytics: null,
          topFriction: null,
          recommendations: null,
          error: err instanceof Error ? err.message : "Failed to load inspection data.",
        });
      });
    return () => controller.abort();
  }, [open, dateInvalid, reqKey, filters]);

  useEffect(() => {
    if (!open) return;
    function onKeyDown(e: KeyboardEvent) {
      if (e.key === "Escape") onClose();
    }
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [open, onClose]);

  if (!open) return null;

  const loading = !dateInvalid && state.key !== reqKey;

  function handleAsk(prompt: string) {
    onClose();
    onAskAssistant(prompt);
  }

  return (
    <div
      className="fixed inset-0 z-50 flex justify-end bg-slate-900/35 backdrop-blur-[1px]"
      role="dialog"
      aria-modal="true"
      aria-label="Explore inspection data"
      onClick={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
    >
      <div className="flex h-full w-full max-w-5xl flex-col bg-[#fafbfc] shadow-2xl">
        <header className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-200 bg-white px-5 py-3.5">
          <div>
            <h2 className="text-sm font-semibold text-slate-900">Explore Inspection Data</h2>
            <p className="text-xs text-slate-500">
              Reference breakdowns across forms, customers, and drop-off patterns · Click any row
              to ask the assistant
            </p>
          </div>
          <div className="flex items-center gap-2">
            <div className="inline-flex rounded-lg border border-slate-200 bg-slate-50 p-0.5 text-xs">
              {(
                [
                  { id: "forms", label: "Forms & Versions" },
                  { id: "customers", label: "Customers" },
                  { id: "dropoffs", label: "Drop-offs & Recs" },
                ] as const
              ).map((item) => (
                <button
                  key={item.id}
                  type="button"
                  onClick={() => setTab(item.id)}
                  className={`rounded-md px-2.5 py-1 font-medium transition ${
                    tab === item.id
                      ? "bg-white text-slate-900 shadow-2xs"
                      : "text-slate-600 hover:text-slate-900"
                  }`}
                >
                  {item.label}
                </button>
              ))}
            </div>
            <button
              type="button"
              onClick={onClose}
              aria-label="Close data explorer"
              className="rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-xs font-medium text-slate-700 transition hover:bg-slate-50"
            >
              Close
            </button>
          </div>
        </header>

        <div className="flex-1 overflow-y-auto px-5 py-5">
          {dateInvalid ? (
            <div className="rounded-xl border border-amber-200 bg-amber-50 p-4 text-xs text-amber-900">
              Start date cannot be after end date. Adjust the date range filter before exploring
              breakdowns.
            </div>
          ) : state.error ? (
            <div className="rounded-xl border border-rose-200 bg-rose-50 p-4 text-xs text-rose-800">
              {state.error}
            </div>
          ) : tab === "forms" ? (
            <FormsAndVersionsView
              filters={filters}
              formAnalytics={state.formAnalytics}
              topFriction={state.topFriction}
              loading={loading}
              onAskAssistant={handleAsk}
              onResetFilters={onResetFilters}
            />
          ) : tab === "customers" ? (
            <CustomersView filters={filters} onAskAssistant={handleAsk} />
          ) : (
            <DropoffsAndRecsView
              filters={filters}
              recommendations={state.recommendations}
              onAskAssistant={handleAsk}
            />
          )}
        </div>
      </div>
    </div>
  );
}
