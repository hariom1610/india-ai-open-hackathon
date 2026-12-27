"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import {
  Activity,
  AlertCircle,
  Check,
  CheckCircle2,
  Loader2,
  Pause,
  Play,
  Radio,
  RefreshCw,
  ShieldCheck,
  Zap,
} from "lucide-react";
import { ApiError, api } from "@/lib/api";
import type { Ball, QuotaHealthResponse, Scoreboard, TierQuota } from "@/lib/types";
import { formatOverBall, getBallBadge } from "@/lib/ballFormat";
import { TiltCard } from "./TiltCard";

interface AdminTabProps {
  matchId: string;
  scoreboard?: Scoreboard | null;
  recentBalls?: Ball[];
}

const INSTANT_OUTCOMES = [
  { code: "0", label: "Dot", sub: "0 runs", style: "border-white/15 bg-white/5 text-slate-200 hover:bg-white/10" },
  { code: "1", label: "Single", sub: "1 run", style: "border-cyan-400/30 bg-cyan-500/12 text-cyan-200 hover:bg-cyan-500/22" },
  { code: "4", label: "Four", sub: "Boundary", style: "border-sky-400/40 bg-sky-500/18 text-sky-200 hover:bg-sky-500/30" },
  { code: "6", label: "Six", sub: "Maximum", style: "border-emerald-400/45 bg-emerald-500/20 text-emerald-200 hover:bg-emerald-500/32" },
  { code: "W", label: "Wicket", sub: "Out!", style: "border-rose-400/45 bg-rose-500/20 text-rose-200 hover:bg-rose-500/32" },
];

function MeterBar({
  label,
  used,
  limit,
}: {
  label: string;
  used: number;
  limit: number;
}) {
  const pct = limit > 0 ? Math.min(100, Math.round((used / limit) * 100)) : 0;
  const barColor =
    pct >= 90
      ? "from-rose-500 to-orange-400"
      : pct >= 70
      ? "from-amber-400 to-yellow-300"
      : "from-emerald-400 to-cyan-400";

  return (
    <div className="space-y-1.5">
      <div className="flex items-center justify-between text-[11px] tabular-nums">
        <span className="font-semibold tracking-wide text-slate-400">{label}</span>
        <span className="text-slate-100">
          {used.toLocaleString()} / {limit.toLocaleString()}{" "}
          <span className="text-slate-400">({pct}%)</span>
        </span>
      </div>
      <div className="h-2.5 w-full overflow-hidden rounded-full bg-white/8 ring-1 ring-inset ring-white/10">
        <div
          className={`h-full rounded-full bg-gradient-to-r transition-all duration-500 ease-out shadow-[0_0_12px_rgba(52,211,153,0.45)] ${barColor}`}
          style={{ width: `${Math.max(pct > 0 ? 3 : 0, pct)}%` }}
        />
      </div>
    </div>
  );
}

function TierCard({
  title,
  tier,
  flashKey,
}: {
  title: string;
  tier: TierQuota;
  flashKey: number;
}) {
  return (
    <TiltCard maxTilt={5}>
      <div
        key={flashKey}
        className={`glass-subcard rounded-2xl p-4 space-y-3 h-full ${
          flashKey > 0 ? "animate-telemetry-flash animate-shimmer-once" : ""
        }`}
      >
        <div className="flex items-center justify-between gap-2">
          <h3 className="text-xs font-bold uppercase tracking-wider accent-text">
            {title}
          </h3>
          <span className="rounded-md border border-white/15 bg-black/35 px-2 py-0.5 text-[10px] font-mono text-slate-200">
            {tier.model}
          </span>
        </div>
        <div className="space-y-2.5">
          <MeterBar label="RPM" used={tier.rpm_used} limit={tier.rpm_limit} />
          <MeterBar label="TPM" used={tier.tpm_used} limit={tier.tpm_limit} />
          <MeterBar label="RPD" used={tier.rpd_used} limit={tier.rpd_limit} />
        </div>
      </div>
    </TiltCard>
  );
}

export function AdminTab({ matchId, scoreboard, recentBalls = [] }: AdminTabProps) {
  const [quota, setQuota] = useState<QuotaHealthResponse | null>(null);
  const [loadingQuota, setLoadingQuota] = useState(true);
  const [isRefreshing, setIsRefreshing] = useState(false);
  const [justRefreshed, setJustRefreshed] = useState(false);
  const [lastUpdated, setLastUpdated] = useState<string | null>(null);
  const [flashKey, setFlashKey] = useState(0);
  const [quotaError, setQuotaError] = useState<string | null>(null);

  const [simRunning, setSimRunning] = useState<boolean | null>(null);
  const [simBusy, setSimBusy] = useState<string | null>(null);
  const [simMessage, setSimMessage] = useState<string | null>(null);
  const [simError, setSimError] = useState<string | null>(null);
  const refreshTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);

  const fetchQuota = useCallback(async (isManual = false) => {
    const startTime = Date.now();
    if (isManual) {
      setIsRefreshing(true);
      setJustRefreshed(false);
    } else {
      setLoadingQuota(true);
    }
    setQuotaError(null);

    try {
      const res = await api.getQuotaHealth();
      setQuota(res);
      setLastUpdated(
        new Date().toLocaleTimeString([], {
          hour: "2-digit",
          minute: "2-digit",
          second: "2-digit",
        })
      );
      if (isManual) {
        // Ensure visible spin feedback even on fast local responses
        const elapsed = Date.now() - startTime;
        const waitMs = Math.max(0, 580 - elapsed);
        if (waitMs > 0) {
          await new Promise((r) => setTimeout(r, waitMs));
        }
        setFlashKey((k) => k + 1);
        setJustRefreshed(true);
        if (refreshTimerRef.current) clearTimeout(refreshTimerRef.current);
        refreshTimerRef.current = setTimeout(() => setJustRefreshed(false), 1800);
      }
    } catch (err) {
      setQuotaError(
        err instanceof ApiError ? err.message : "Failed to load quota metrics."
      );
    } finally {
      setLoadingQuota(false);
      setIsRefreshing(false);
    }
  }, []);

  const checkSimStatus = useCallback(async () => {
    try {
      const res = await api.simulateMatch(matchId, { action: "status" });
      setSimRunning(res.status === "running" || res.status === "started");
    } catch {
      // Non-fatal if status check fails on initial load
    }
  }, [matchId]);

  useEffect(() => {
    void fetchQuota(false);
    void checkSimStatus();
    const timer = setInterval(() => void fetchQuota(false), 10000);
    return () => {
      clearInterval(timer);
      if (refreshTimerRef.current) clearTimeout(refreshTimerRef.current);
    };
  }, [fetchQuota, checkSimStatus]);

  const handleToggleAutoSim = async (action: "start" | "stop") => {
    setSimBusy(action);
    setSimError(null);
    setSimMessage(null);
    try {
      const res = await api.simulateMatch(
        matchId,
        action === "stop" ? { action: "stop" } : undefined
      );
      setSimRunning(res.status === "started" || res.status === "running");
      setSimMessage(res.message || `Simulator status: ${res.status}`);
      void fetchQuota(false);
    } catch (err) {
      setSimError(
        err instanceof ApiError ? err.message : "Unable to update simulator."
      );
    } finally {
      setSimBusy(null);
    }
  };

  const handleInstantBall = async (outcome: string) => {
    setSimBusy(outcome);
    setSimError(null);
    setSimMessage(null);
    try {
      const res = await api.simulateMatch(matchId, { outcome });
      setSimMessage(res.message || `Simulated delivery: ${outcome}`);
      void fetchQuota(false);
    } catch (err) {
      setSimError(
        err instanceof ApiError ? err.message : "Unable to emit simulated ball."
      );
    } finally {
      setSimBusy(null);
    }
  };

  const previewBalls = recentBalls.slice(0, 5);

  return (
    <div className="space-y-4 animate-fade-up-3d">
      {/* Simulation Controls */}
      <section className="glass-panel rounded-3xl p-4 sm:p-6">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex items-center gap-2.5">
            <div className="flex h-9 w-9 items-center justify-center rounded-xl bg-amber-500/18 ring-1 ring-amber-400/35 shadow-inner">
              <ShieldCheck className="h-4.5 w-4.5 text-amber-300" aria-hidden="true" />
            </div>
            <div>
              <h2 className="text-base font-bold text-white tracking-tight">
                Match Simulator Control
              </h2>
              <p className="text-xs text-slate-400">
                Auto-stream deliveries every few seconds or fire an instant ball on{" "}
                <code className="rounded bg-white/10 px-1.5 py-0.5 text-[11px] text-slate-100">
                  {matchId}
                </code>
              </p>
            </div>
          </div>

          <div className="flex items-center gap-2">
            <span
              className={`inline-flex items-center gap-1.5 rounded-full border px-3 py-1 text-[10px] font-bold uppercase tracking-wider ${
                simRunning
                  ? "border-emerald-400/45 bg-emerald-500/18 text-emerald-200 shadow-[0_0_16px_rgba(16,185,129,0.28)]"
                  : "border-white/15 bg-white/5 text-slate-300"
              }`}
            >
              <Radio
                className={`h-3 w-3 ${simRunning ? "animate-pulse text-emerald-300" : "text-slate-400"}`}
              />
              {simRunning === null
                ? "Checking..."
                : simRunning
                ? "Auto-Stream Active"
                : "Stream Paused"}
            </span>
          </div>
        </div>

        {/* Auto Start / Stop controls + live score snapshot */}
        <div className="mt-5 grid grid-cols-1 gap-3 md:grid-cols-12">
          <div className="glass-subcard md:col-span-7 rounded-2xl p-3.5 flex flex-wrap items-center gap-2.5">
            <button
              type="button"
              onClick={() => void handleToggleAutoSim("start")}
              disabled={simBusy !== null || simRunning === true}
              className="accent-btn inline-flex flex-1 min-w-[140px] items-center justify-center gap-2 rounded-xl px-4 py-2.5 text-sm font-bold disabled:opacity-45 disabled:cursor-not-allowed"
            >
              {simBusy === "start" ? (
                <Loader2 className="h-4 w-4 animate-spin" />
              ) : (
                <Play className="h-4 w-4" />
              )}
              Start Auto Stream
            </button>

            <button
              type="button"
              onClick={() => void handleToggleAutoSim("stop")}
              disabled={simBusy !== null || simRunning === false}
              className="inline-flex flex-1 min-w-[120px] items-center justify-center gap-2 rounded-xl border border-rose-400/35 bg-rose-500/15 px-4 py-2.5 text-sm font-semibold text-rose-200 transition hover:bg-rose-500/25 disabled:opacity-40 disabled:cursor-not-allowed"
            >
              {simBusy === "stop" ? (
                <Loader2 className="h-4 w-4 animate-spin" />
              ) : (
                <Pause className="h-4 w-4" />
              )}
              Pause Stream
            </button>
          </div>

          <div className="glass-subcard md:col-span-5 rounded-2xl px-4 py-3 flex items-center justify-between gap-3">
            <div>
              <p className="text-[10px] font-bold uppercase tracking-wider text-slate-400">
                Live Score Snapshot
              </p>
              <p className="mt-0.5 text-xl font-black text-white tabular-nums">
                {scoreboard ? `${scoreboard.runs}/${scoreboard.wickets}` : "—"}
                {scoreboard && (
                  <span className="ml-1.5 text-xs font-medium text-slate-400">
                    ({scoreboard.overs} ov)
                  </span>
                )}
              </p>
            </div>
            <div className="text-right">
              <p className="text-[10px] font-semibold uppercase tracking-wider text-slate-400">
                Balls Logged
              </p>
              <p className="mt-0.5 text-lg font-bold accent-text tabular-nums">
                {scoreboard?.last_seq ?? 0}
              </p>
            </div>
          </div>
        </div>

        {/* Instant Delivery Triggers */}
        <div className="mt-4">
          <div className="mb-2 flex items-center gap-1.5 text-[11px] font-semibold uppercase tracking-wider text-slate-300">
            <Zap className="h-3.5 w-3.5 text-amber-300" />
            Fire Instant Delivery
          </div>
          <div className="grid grid-cols-2 gap-2 sm:grid-cols-5">
            {INSTANT_OUTCOMES.map((item) => {
              const busy = simBusy === item.code;
              return (
                <button
                  key={item.code}
                  type="button"
                  onClick={() => void handleInstantBall(item.code)}
                  disabled={simBusy !== null}
                  className={`group relative overflow-hidden rounded-xl border px-3 py-2.5 text-left transition-all duration-200 hover:-translate-y-0.5 active:scale-95 disabled:opacity-50 ${item.style}`}
                >
                  <div className="flex items-center justify-between gap-1">
                    <span className="text-sm font-black tabular-nums">{item.label}</span>
                    {busy ? (
                      <Loader2 className="h-3.5 w-3.5 animate-spin" />
                    ) : (
                      <span className="text-xs font-mono opacity-80">{item.code}</span>
                    )}
                  </div>
                  <p className="text-[10px] opacity-70">{item.sub}</p>
                </button>
              );
            })}
          </div>
        </div>

        {simMessage && (
          <div className="animate-fade-up-3d mt-3.5 flex items-center gap-2 rounded-xl border border-emerald-400/40 bg-emerald-500/14 px-3.5 py-2.5 text-xs text-emerald-100">
            <CheckCircle2 className="h-4 w-4 shrink-0 text-emerald-300" />
            <span>{simMessage}</span>
          </div>
        )}
        {simError && (
          <div className="animate-fade-up-3d mt-3.5 flex items-center gap-2 rounded-xl border border-rose-400/40 bg-rose-500/14 px-3.5 py-2.5 text-xs text-rose-100">
            <AlertCircle className="h-4 w-4 shrink-0 text-rose-300" />
            <span>{simError}</span>
          </div>
        )}

        {/* Recent simulated deliveries preview */}
        {previewBalls.length > 0 && (
          <div className="mt-4 border-t border-white/10 pt-3.5">
            <p className="mb-2 text-[10px] font-bold uppercase tracking-wider text-slate-400">
              Latest Simulated Deliveries
            </p>
            <div className="flex flex-wrap gap-2">
              {previewBalls.map((ball) => {
                const badge = getBallBadge(ball);
                return (
                  <div
                    key={ball.seq}
                    className="animate-ball-pop glass-subcard inline-flex items-center gap-2 rounded-full pl-1 pr-3 py-1"
                  >
                    <span
                      className={`inline-flex h-6 min-w-6 items-center justify-center rounded-full px-1.5 text-[11px] font-extrabold tabular-nums ${badge.className}`}
                    >
                      {badge.label}
                    </span>
                    <span className="text-[11px] text-slate-200 tabular-nums">
                      {formatOverBall(ball)}{" "}
                      <span className="text-slate-400">{ball.batter}</span>
                    </span>
                  </div>
                );
              })}
            </div>
          </div>
        )}
      </section>

      {/* AI Quota Health */}
      <section className="glass-panel rounded-3xl p-4 sm:p-6">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex items-center gap-2.5">
            <div className="flex h-9 w-9 items-center justify-center rounded-xl accent-badge">
              <Activity className="h-4.5 w-4.5" aria-hidden="true" />
            </div>
            <div>
              <h2 className="text-base font-bold text-white tracking-tight">
                AI Quota Telemetry
              </h2>
              <p className="text-[11px] text-slate-400 tabular-nums">
                {lastUpdated ? `Last synced at ${lastUpdated}` : "Auto-syncing every 10s"}
              </p>
            </div>
          </div>

          <button
            type="button"
            onClick={() => void fetchQuota(true)}
            disabled={isRefreshing}
            className={`inline-flex items-center gap-2 rounded-xl border px-3.5 py-2 text-xs font-semibold transition-all duration-200 active:scale-95 disabled:opacity-75 ${
              isRefreshing
                ? "border-amber-400/45 bg-amber-500/18 text-amber-100 shadow-[0_0_20px_rgba(245,158,11,0.25)]"
                : justRefreshed
                ? "border-emerald-400/45 bg-emerald-500/18 text-emerald-100 shadow-[0_0_20px_rgba(16,185,129,0.25)]"
                : "border-white/15 bg-white/8 text-slate-100 hover:border-white/30 hover:bg-white/14"
            }`}
          >
            {justRefreshed && !isRefreshing ? (
              <Check className="h-3.5 w-3.5 text-emerald-300" />
            ) : (
              <RefreshCw
                className={`h-3.5 w-3.5 ${isRefreshing ? "animate-spin-fast text-amber-300" : ""}`}
              />
            )}
            <span>
              {isRefreshing
                ? "Refreshing..."
                : justRefreshed
                ? "Updated"
                : "Refresh Telemetry"}
            </span>
          </button>
        </div>

        {quotaError && (
          <div className="mt-3.5 flex items-center gap-2 rounded-xl border border-rose-400/40 bg-rose-500/12 px-3.5 py-2.5 text-xs text-rose-100">
            <AlertCircle className="h-4 w-4 shrink-0 text-rose-300" />
            <span>{quotaError}</span>
          </div>
        )}

        {quota ? (
          <div className="mt-4 grid grid-cols-1 gap-3.5 md:grid-cols-3">
            <TierCard title="Tier 1 — Fast" tier={quota.tiers.tier1} flashKey={flashKey} />
            <TierCard title="Tier 2 — Balanced" tier={quota.tiers.tier2} flashKey={flashKey} />
            <TierCard title="Tier 3 — Heavy" tier={quota.tiers.tier3} flashKey={flashKey} />
          </div>
        ) : loadingQuota ? (
          <div className="mt-4 grid grid-cols-1 gap-3.5 md:grid-cols-3">
            {[1, 2, 3].map((i) => (
              <div
                key={i}
                className="glass-subcard h-36 animate-pulse rounded-2xl"
              />
            ))}
          </div>
        ) : null}
      </section>
    </div>
  );
}
