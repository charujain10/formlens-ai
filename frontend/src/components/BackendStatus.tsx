"use client";

import { useEffect, useState } from "react";

import {
  fetchChatStatus,
  fetchHealth,
  type ChatStatus,
  type HealthResponse,
} from "@/lib/api";

type State =
  | { kind: "loading" }
  | { kind: "ok"; health: HealthResponse; chat: ChatStatus }
  | { kind: "error"; message: string };

export function BackendStatus({ variant = "light" }: { variant?: "light" | "dark" }) {
  const [state, setState] = useState<State>({ kind: "loading" });

  useEffect(() => {
    const controller = new AbortController();
    Promise.all([fetchHealth(controller.signal), fetchChatStatus(controller.signal)])
      .then(([health, chat]) => setState({ kind: "ok", health, chat }))
      .catch((err: unknown) => {
        if (controller.signal.aborted) return;
        setState({
          kind: "error",
          message: err instanceof Error ? err.message : "Backend unreachable",
        });
      });
    return () => controller.abort();
  }, []);

  if (state.kind === "loading") {
    return (
      <span
        className={`inline-flex items-center gap-1.5 rounded-full border px-2.5 py-1 text-xs ${
          variant === "dark"
            ? "border-slate-700 bg-slate-800/80 text-slate-300"
            : "border-slate-200 bg-white text-slate-500"
        }`}
      >
        <span className="h-2 w-2 rounded-full bg-amber-400 animate-pulse" aria-hidden />
        Connecting…
      </span>
    );
  }

  if (state.kind === "error") {
    return (
      <span
        className={`inline-flex items-center gap-1.5 rounded-full border px-2.5 py-1 text-xs font-medium ${
          variant === "dark"
            ? "border-rose-500/30 bg-rose-500/10 text-rose-300"
            : "border-rose-300/60 bg-rose-50 px-2.5 py-1 text-rose-700"
        }`}
        title={state.message}
      >
        <span className="h-2 w-2 rounded-full bg-rose-500" aria-hidden />
        Offline
      </span>
    );
  }

  const configured = state.chat.configured;
  const cls =
    variant === "dark"
      ? configured
        ? "border-emerald-500/30 bg-emerald-500/10 text-emerald-300"
        : "border-amber-500/30 bg-amber-500/10 text-amber-300"
      : configured
        ? "border-emerald-200 bg-emerald-50 text-emerald-800"
        : "border-amber-200 bg-amber-50 text-amber-800";

  return (
    <span
      className={`inline-flex items-center gap-1.5 rounded-full border px-2.5 py-1 text-xs font-medium ${cls}`}
      title={`${state.health.service} v${state.health.version} · ${state.chat.model}`}
    >
      <span
        className={`h-2 w-2 rounded-full ${configured ? "bg-emerald-500" : "bg-amber-500"}`}
        aria-hidden
      />
      {configured ? "Connected" : "Setup needed"}
    </span>
  );
}
