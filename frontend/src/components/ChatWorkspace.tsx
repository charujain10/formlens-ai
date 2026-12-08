"use client";

import { useEffect, useMemo, useRef, useState } from "react";

import { MetricDefinitionsModal } from "@/components/AnalyticsViews";
import { BackendStatus } from "@/components/BackendStatus";
import { DataExplorerDrawer } from "@/components/DataExplorerDrawer";
import {
  MetricCards,
  ResponseEvidenceFooter,
  VisualChartBlock,
  VisualTableBlock,
} from "@/components/EvidenceWidgets";
import { ActiveFilterPills, countActiveFilters, FilterBar } from "@/components/FilterBar";
import { MarkdownContent } from "@/components/MarkdownContent";
import {
  ApiError,
  clearChatSession,
  fetchMetadata,
  sendChatMessage,
  type AnalyticsFilterParams,
  type ChatResponse,
  type MetadataResponse,
} from "@/lib/api";

type ChatMessage =
  | { id: string; role: "user"; content: string; time: string; scopeTag?: string }
  | { id: string; role: "assistant"; data: ChatResponse; time: string };

const SUGGESTED_QUESTIONS: readonly { title: string; category: string; prompt: string }[] = [
  {
    title: "Which inspection form has the highest friction?",
    category: "Form friction",
    prompt: "Which inspection form has the highest friction?",
  },
  {
    title: "Which fields have the highest correction rate?",
    category: "Field edits",
    prompt: "Which fields have the highest correction rate?",
  },
  {
    title: "Compare Winding Resistance v1 and v2.",
    category: "Version change",
    prompt: "Compare Winding Resistance v1 and v2.",
  },
  {
    title: "Where are engineers abandoning inspection forms?",
    category: "Drop-offs",
    prompt: "Where are engineers abandoning inspection forms?",
  },
  {
    title: "Are there differences in TTR usability across customers?",
    category: "Customers",
    prompt: "Are there differences in TTR usability across customers?",
  },
];

function nowTimeLabel(): string {
  return new Date().toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
}

function formatErrorMessage(err: unknown): string {
  if (err instanceof ApiError) {
    if (err.status === 429) {
      return "Rate limit reached. Wait a few seconds and click Retry.";
    }
    if (err.status === 503) {
      return `Assistant unavailable: ${err.message}`;
    }
    return err.message;
  }
  if (err instanceof Error) {
    return `Could not reach FormLens AI (${err.message}). Confirm the backend service is running.`;
  }
  return "An unexpected error occurred.";
}

function describeActiveScope(filters: AnalyticsFilterParams): string | null {
  const parts: string[] = [];
  if (filters.customer_id) parts.push(`customer_id=${filters.customer_id}`);
  if (filters.form_code) parts.push(`form_code=${filters.form_code}`);
  if (filters.form_version_id) parts.push(`form_version_id=${filters.form_version_id}`);
  if (filters.start_date) parts.push(`start_date=${filters.start_date}`);
  if (filters.end_date) parts.push(`end_date=${filters.end_date}`);
  return parts.length ? parts.join(", ") : null;
}

export function ChatWorkspace() {
  const [sidebarOpen, setSidebarOpen] = useState(false);
  const [filtersOpen, setFiltersOpen] = useState(false);
  const [explorerOpen, setExplorerOpen] = useState(false);
  const [defsOpen, setDefsOpen] = useState(false);

  const [metadata, setMetadata] = useState<MetadataResponse | null>(null);
  const [filters, setFilters] = useState<AnalyticsFilterParams>({});

  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [sessionId, setSessionId] = useState<string | null>(null);
  const [input, setInput] = useState("");
  const [chatLoading, setChatLoading] = useState(false);
  const [error, setError] = useState<{ message: string; lastPrompt: string } | null>(null);
  const [copiedId, setCopiedId] = useState<string | null>(null);

  const bottomRef = useRef<HTMLDivElement | null>(null);
  const inputRef = useRef<HTMLTextAreaElement | null>(null);

  useEffect(() => {
    const controller = new AbortController();
    fetchMetadata(controller.signal)
      .then(setMetadata)
      .catch(() => undefined);
    return () => controller.abort();
  }, []);

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages, chatLoading, error]);

  const activeScope = useMemo(() => describeActiveScope(filters), [filters]);
  const activeFilterCount = useMemo(() => countActiveFilters(filters), [filters]);

  const userQueries = useMemo(
    () => messages.filter((m): m is Extract<ChatMessage, { role: "user" }> => m.role === "user"),
    [messages]
  );

  async function submitQuestion(text: string, opts?: { appendUser?: boolean }) {
    const trimmed = text.trim();
    if (!trimmed || chatLoading) return;

    setSidebarOpen(false);
    const shouldAppendUser = opts?.appendUser ?? true;
    const payloadPrompt =
      activeScope && !trimmed.includes("[Active Scope:")
        ? `${trimmed}\n\n[Active Scope Filters: ${activeScope}]`
        : trimmed;

    setError(null);
    if (shouldAppendUser) {
      setMessages((prev) => [
        ...prev,
        {
          id: `u-${Date.now()}-${Math.random()}`,
          role: "user",
          content: trimmed,
          time: nowTimeLabel(),
          scopeTag: activeScope ?? undefined,
        },
      ]);
      setInput("");
    }
    setChatLoading(true);

    try {
      const response = await sendChatMessage(payloadPrompt, sessionId);
      setSessionId(response.session_id);
      setMessages((prev) => [
        ...prev,
        {
          id: `a-${Date.now()}-${Math.random()}`,
          role: "assistant",
          data: response,
          time: nowTimeLabel(),
        },
      ]);
    } catch (err: unknown) {
      setError({ message: formatErrorMessage(err), lastPrompt: trimmed });
    } finally {
      setChatLoading(false);
      inputRef.current?.focus();
    }
  }

  function handleResetChat() {
    if (chatLoading) return;
    if (sessionId) {
      void clearChatSession(sessionId);
    }
    setSessionId(null);
    setMessages([]);
    setError(null);
    setInput("");
    setSidebarOpen(false);
    inputRef.current?.focus();
  }

  function handleKeyDown(e: React.KeyboardEvent<HTMLTextAreaElement>) {
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      void submitQuestion(input);
    }
  }

  function handleCopy(id: string, text: string) {
    if (typeof navigator !== "undefined" && navigator.clipboard) {
      void navigator.clipboard.writeText(text).then(() => {
        setCopiedId(id);
        setTimeout(() => setCopiedId((curr) => (curr === id ? null : curr)), 1600);
      });
    }
  }

  return (
    <div className="flex h-screen w-full overflow-hidden bg-[#fafbfc] text-slate-900">
      {/* Mobile Sidebar Backdrop */}
      {sidebarOpen && (
        <div
          className="fixed inset-0 z-30 bg-slate-900/40 lg:hidden"
          onClick={() => setSidebarOpen(false)}
          aria-hidden
        />
      )}

      {/* Slim Conversation-First Left Sidebar */}
      <aside
        className={`fixed inset-y-0 left-0 z-40 flex w-[252px] shrink-0 flex-col bg-[#0b1224] text-slate-200 transition-transform duration-200 lg:static lg:translate-x-0 ${
          sidebarOpen ? "translate-x-0" : "-translate-x-full"
        }`}
      >
        <div className="flex items-center gap-2.5 border-b border-slate-800/80 px-4 py-4">
          <div className="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg bg-gradient-to-br from-indigo-500 to-blue-600 text-xs font-bold text-white shadow-sm">
            FL
          </div>
          <div className="min-w-0">
            <p className="truncate text-sm font-semibold tracking-tight text-white">FormLens AI</p>
            <p className="truncate text-[11px] text-slate-400">Inspection Usability</p>
          </div>
        </div>

        <div className="p-3">
          <button
            type="button"
            onClick={handleResetChat}
            disabled={chatLoading}
            className="flex w-full items-center justify-center gap-1.5 rounded-lg bg-indigo-600 px-3 py-2 text-xs font-medium text-white shadow-xs transition hover:bg-indigo-500 disabled:opacity-50"
          >
            <span aria-hidden className="text-sm leading-none">+</span>
            <span>New conversation</span>
          </button>
        </div>

        <div className="flex-1 overflow-y-auto px-3 py-2">
          <p className="px-2 pb-1.5 text-[10px] font-semibold uppercase tracking-wider text-slate-500">
            {userQueries.length > 0 ? "This conversation" : "Starter topics"}
          </p>

          {userQueries.length > 0 ? (
            <div className="space-y-1">
              {userQueries.map((q) => (
                <button
                  key={q.id}
                  type="button"
                  onClick={() => {
                    setSidebarOpen(false);
                    inputRef.current?.focus();
                  }}
                  title={q.content}
                  className="w-full rounded-lg border border-slate-800/70 bg-slate-900/50 px-2.5 py-2 text-left text-xs text-slate-300 transition hover:bg-slate-800/70"
                >
                  <p className="line-clamp-2 leading-snug">{q.content}</p>
                  <span className="mt-1 block text-[10px] text-slate-500 tabular-nums">
                    {q.time}
                  </span>
                </button>
              ))}
            </div>
          ) : (
            <div className="space-y-1">
              {SUGGESTED_QUESTIONS.map((item) => (
                <button
                  key={item.title}
                  type="button"
                  disabled={chatLoading}
                  onClick={() => void submitQuestion(item.prompt)}
                  className="w-full rounded-lg px-2.5 py-2 text-left text-xs text-slate-300 transition hover:bg-slate-800/75 hover:text-white disabled:opacity-50"
                >
                  <p className="line-clamp-2 leading-snug">{item.title}</p>
                </button>
              ))}
            </div>
          )}
        </div>

        <div className="space-y-2 border-t border-slate-800/80 p-3">
          <div className="space-y-0.5">
            <button
              type="button"
              onClick={() => {
                setSidebarOpen(false);
                setExplorerOpen(true);
              }}
              className="flex w-full items-center justify-between rounded-lg px-2.5 py-2 text-xs font-medium text-slate-300 transition hover:bg-slate-800/75 hover:text-white"
            >
              <span>Explore Data</span>
              <span className="text-[11px] text-slate-500">↗</span>
            </button>
            <button
              type="button"
              onClick={() => {
                setSidebarOpen(false);
                setDefsOpen(true);
              }}
              className="flex w-full items-center justify-between rounded-lg px-2.5 py-2 text-xs font-medium text-slate-300 transition hover:bg-slate-800/75 hover:text-white"
            >
              <span>Metric Definitions</span>
              <span className="text-[11px] text-slate-500">?</span>
            </button>
          </div>

          <div className="flex items-center justify-between gap-2 border-t border-slate-800/70 pt-2.5 px-1">
            <BackendStatus variant="dark" />
            <span
              className="text-[10px] text-slate-400"
              title="All metrics use synthetic inspection data (Jun–Nov 2026)"
            >
              Demo Data
            </span>
          </div>
        </div>
      </aside>

      {/* Main Conversational Canvas */}
      <div className="flex min-w-0 flex-1 flex-col">
        <header className="flex shrink-0 items-center justify-between gap-3 border-b border-slate-200/80 bg-white/90 px-4 py-2.5 backdrop-blur-xs sm:px-6">
          <div className="flex min-w-0 items-center gap-2.5">
            <button
              type="button"
              onClick={() => setSidebarOpen(true)}
              aria-label="Open navigation"
              className="inline-flex h-8 w-8 items-center justify-center rounded-lg border border-slate-200 text-slate-600 hover:bg-slate-50 lg:hidden"
            >
              ☰
            </button>
            <div className="flex min-w-0 items-center gap-2">
              <h1 className="truncate text-sm font-semibold text-slate-900">
                FormLens AI Assistant
              </h1>
              <span
                className="hidden rounded-full border border-slate-200 bg-slate-50 px-2 py-0.5 text-[11px] font-medium text-slate-600 sm:inline-flex"
                title="Metrics are illustrative and use synthetic inspection records (Jun 1 – Nov 30, 2026)"
              >
                Synthetic Data (Demo)
              </span>
            </div>
          </div>

          <div className="flex shrink-0 items-center gap-2">
            <button
              type="button"
              onClick={() => setFiltersOpen((v) => !v)}
              aria-expanded={filtersOpen}
              className={`inline-flex items-center gap-1.5 rounded-lg border px-2.5 py-1.5 text-xs font-medium transition ${
                filtersOpen || activeFilterCount > 0
                  ? "border-indigo-200 bg-indigo-50/70 text-indigo-800"
                  : "border-slate-200 bg-white text-slate-700 hover:bg-slate-50"
              }`}
            >
              <span>Filters</span>
              {activeFilterCount > 0 && (
                <span className="rounded-full bg-indigo-600 px-1.5 py-0.2 text-[10px] font-semibold text-white tabular-nums">
                  {activeFilterCount}
                </span>
              )}
            </button>

            {messages.length > 0 && (
              <button
                type="button"
                onClick={handleResetChat}
                disabled={chatLoading}
                className="inline-flex items-center rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-xs font-medium text-slate-700 transition hover:bg-slate-50 disabled:opacity-50 lg:hidden"
              >
                New chat
              </button>
            )}
          </div>
        </header>

        {filtersOpen && (
          <FilterBar
            metadata={metadata}
            filters={filters}
            onChange={setFilters}
            onReset={() => setFilters({})}
            onClose={() => setFiltersOpen(false)}
          />
        )}

        {/* Scrollable Chat Thread */}
        <div className="flex-1 overflow-y-auto px-4 py-6 sm:px-6">
          <div className="mx-auto flex w-full max-w-3xl flex-col">
            {messages.length === 0 ? (
              <div className="mx-auto w-full max-w-2xl py-6 sm:py-10">
                <div className="text-center">
                  <div className="mx-auto mb-3 inline-flex h-10 w-10 items-center justify-center rounded-xl bg-gradient-to-br from-indigo-600 to-blue-600 text-xs font-bold text-white shadow-xs">
                    FL
                  </div>
                  <h2 className="text-xl font-semibold tracking-tight text-slate-900 sm:text-2xl">
                    Ask about inspection form usability
                  </h2>
                  <p className="mx-auto mt-2 max-w-lg text-sm leading-relaxed text-slate-600">
                    Investigate form friction, field corrections, drop-off hotspots, version changes,
                    and customer comparisons across synthetic June–November 2026 records.
                  </p>
                </div>

                <div className="mt-7 grid grid-cols-1 gap-2.5 sm:grid-cols-2">
                  {SUGGESTED_QUESTIONS.map((item, idx) => (
                    <button
                      key={item.title}
                      type="button"
                      disabled={chatLoading}
                      onClick={() => void submitQuestion(item.prompt)}
                      className={`group flex flex-col justify-start rounded-xl border border-slate-200/90 bg-white px-4 py-3 text-left transition hover:border-indigo-300 hover:bg-indigo-50/20 disabled:opacity-50 ${
                        idx === SUGGESTED_QUESTIONS.length - 1 ? "sm:col-span-2" : ""
                      }`}
                    >
                      <div className="flex items-center justify-between gap-2">
                        <span className="text-[11px] font-medium text-indigo-700">
                          {item.category}
                        </span>
                        <span className="text-xs text-slate-400 transition group-hover:translate-x-0.5 group-hover:text-indigo-600">
                          →
                        </span>
                      </div>
                      <p className="mt-1 text-[13.5px] font-medium text-slate-800">{item.title}</p>
                    </button>
                  ))}
                </div>

                <p className="mt-6 text-center text-xs text-slate-400">
                  Focused on form usability metrics only — not transformer electrical health or
                  individual engineer rankings.
                </p>
              </div>
            ) : (
              <div className="space-y-6 pb-4">
                {messages.map((msg) =>
                  msg.role === "user" ? (
                    <div key={msg.id} className="flex justify-end">
                      <div className="max-w-[85%] rounded-2xl rounded-tr-sm border border-slate-200/80 bg-slate-100 px-4 py-2.5 text-slate-900 sm:max-w-[75%]">
                        <p className="whitespace-pre-wrap text-[14.5px] leading-relaxed">
                          {msg.content}
                        </p>
                        <div className="mt-1 flex items-center justify-end gap-2 text-[10px] text-slate-500">
                          {msg.scopeTag && (
                            <span className="rounded bg-white px-1.5 py-0.5 font-medium text-slate-600 ring-1 ring-slate-200/80">
                              Scoped
                            </span>
                          )}
                          <span className="tabular-nums">{msg.time}</span>
                        </div>
                      </div>
                    </div>
                  ) : (
                    <article
                      key={msg.id}
                      className="space-y-3.5 rounded-2xl border border-slate-200/90 bg-white px-5 py-4 shadow-2xs"
                    >
                      <div className="flex items-center justify-between gap-2">
                        <div className="flex items-center gap-2">
                          <span className="inline-flex h-6 w-6 items-center justify-center rounded-md bg-gradient-to-br from-indigo-600 to-blue-600 text-[10px] font-bold text-white">
                            FL
                          </span>
                          <span className="text-xs font-semibold text-slate-900">FormLens AI</span>
                          <span className="text-[11px] text-slate-400 tabular-nums">{msg.time}</span>
                        </div>
                        <button
                          type="button"
                          onClick={() => handleCopy(msg.id, msg.data.answer)}
                          className="rounded-md px-2 py-1 text-[11px] font-medium text-slate-500 transition hover:bg-slate-100 hover:text-slate-800"
                        >
                          {copiedId === msg.id ? "Copied" : "Copy"}
                        </button>
                      </div>

                      <MarkdownContent content={msg.data.answer} />

                      {msg.data.metric_cards.length > 0 && (
                        <MetricCards cards={msg.data.metric_cards} />
                      )}

                      {msg.data.chart ? (
                        <VisualChartBlock chart={msg.data.chart} />
                      ) : msg.data.table ? (
                        <VisualTableBlock table={msg.data.table} />
                      ) : null}

                      <ResponseEvidenceFooter
                        provenance={msg.data.provenance}
                        metricDefinitions={metadata?.metric_definitions}
                        supportingTable={msg.data.chart ? msg.data.table : null}
                      />

                      {msg.data.follow_up_suggestions.length > 0 && (
                        <div className="flex flex-wrap items-center gap-1.5 border-t border-slate-100 pt-2.5">
                          <span className="mr-0.5 text-[11px] font-medium text-slate-400">
                            Follow-up:
                          </span>
                          {msg.data.follow_up_suggestions.map((prompt) => (
                            <button
                              key={prompt}
                              type="button"
                              disabled={chatLoading}
                              onClick={() => void submitQuestion(prompt)}
                              className="rounded-full border border-slate-200 bg-slate-50 px-3 py-1 text-xs font-medium text-slate-700 transition hover:border-indigo-300 hover:bg-indigo-50/50 hover:text-indigo-800 disabled:opacity-50"
                            >
                              {prompt}
                            </button>
                          ))}
                        </div>
                      )}
                    </article>
                  )
                )}

                {chatLoading && (
                  <div className="rounded-2xl border border-slate-200/80 bg-white px-5 py-4">
                    <div className="flex items-center gap-2.5 text-sm text-slate-600">
                      <span
                        className="h-2 w-2 rounded-full bg-indigo-500 animate-pulse"
                        aria-hidden
                      />
                      <span>Analysing inspection data…</span>
                    </div>
                  </div>
                )}

                {error && (
                  <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-rose-200 bg-rose-50 px-4 py-3 text-xs text-rose-900">
                    <span>{error.message}</span>
                    <button
                      type="button"
                      onClick={() => void submitQuestion(error.lastPrompt, { appendUser: false })}
                      className="rounded-lg border border-rose-300 bg-white px-3 py-1 font-medium text-rose-800 transition hover:bg-rose-100"
                    >
                      Retry
                    </button>
                  </div>
                )}

                <div ref={bottomRef} />
              </div>
            )}
          </div>
        </div>

        {/* Clean Bottom Chat Composer */}
        <div className="shrink-0 border-t border-slate-200/80 bg-white px-4 py-3 sm:px-6">
          <div className="mx-auto max-w-3xl">
            <ActiveFilterPills
              metadata={metadata}
              filters={filters}
              onChange={setFilters}
              onReset={() => setFilters({})}
            />

            <div className="flex items-end gap-2 rounded-2xl border border-slate-200 bg-[#fafbfc] px-3.5 py-2 transition focus-within:border-indigo-400 focus-within:bg-white focus-within:ring-2 focus-within:ring-indigo-100">
              <textarea
                ref={inputRef}
                rows={1}
                value={input}
                onChange={(e) => setInput(e.target.value)}
                onKeyDown={handleKeyDown}
                placeholder="Ask a question about form friction, drop-offs, versions, or customers…"
                aria-label="Ask FormLens AI"
                disabled={chatLoading}
                className="max-h-32 flex-1 resize-none bg-transparent py-1 text-[14.5px] text-slate-900 placeholder:text-slate-400 focus:outline-none disabled:opacity-60"
              />
              <button
                type="button"
                disabled={chatLoading || !input.trim()}
                onClick={() => void submitQuestion(input)}
                className="inline-flex h-8 shrink-0 items-center justify-center rounded-xl bg-indigo-600 px-3.5 text-xs font-semibold text-white transition hover:bg-indigo-500 disabled:cursor-not-allowed disabled:bg-slate-200 disabled:text-slate-400"
              >
                Send
              </button>
            </div>
          </div>
        </div>
      </div>

      {/* Secondary Slide-Over Data Explorer */}
      <DataExplorerDrawer
        open={explorerOpen}
        onClose={() => setExplorerOpen(false)}
        filters={filters}
        onResetFilters={() => setFilters({})}
        onAskAssistant={(prompt) => void submitQuestion(prompt)}
      />

      {/* Metric Definitions Modal */}
      {defsOpen && <MetricDefinitionsModal metadata={metadata} onClose={() => setDefsOpen(false)} />}
    </div>
  );
}
