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
import { AnimatedNumber, TextEffect, TextMorph } from "./motion";

interface AdminTabProps {
  matchId: string;
  scoreboard?: Scoreboard | null;
  recentBalls?: Ball[];
}

const INSTANT_OUTCOMES = [
  { code: "0", label: "Dot", sub: "0 runs", style: "border-line bg-surface-subtle text-ink hover:bg-surface" },
  { code: "1", label: "Single", sub: "1 run", style: "border-line bg-surface text-ink hover:bg-surface-subtle" },
  { code: "4", label: "Four", sub: "Boundary", style: "border-four-line bg-four-tint text-four hover:bg-surface" },
  { code: "6", label: "Six", sub: "Maximum", style: "border-six-line bg-six-tint text-six hover:bg-surface" },
  { code: "W", label: "Wicket", sub: "Out", style: "border-wicket-line bg-wicket-tint text-wicket hover:bg-surface" },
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
      ? "bg-wicket"
      : pct >= 70
      ? "bg-six"
      : "bg-primary";

  return (
    <div className="space-y-1">
      <div className="flex items-center justify-between text-[11px] tabular-nums">
        <span className="font-semibold tracking-wide text-muted">{label}</span>
        <span className="text-ink">
          {used.toLocaleString()} / {limit.toLocaleString()}{" "}
          <span className="text-muted">({pct}%)</span>
        </span>
      </div>
      <div className="h-2 w-full overflow-hidden rounded-full bg-surface border border-line">
        <div
          className={`h-full transition-all duration-300 ${barColor}`}
          style={{ width: `${Math.max(pct > 0 ? 3 : 0, pct)}%` }}
        />
      </div>
    </div>
  );
}

function TierCard({ title, tier }: { title: string; tier: TierQuota }) {
  return (
    <div className="kb-surface-subtle rounded-xl p-4 space-y-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h3 className="text-xs font-bold uppercase tracking-wider text-primary">
          {title}
        </h3>
        <span className="rounded border border-line bg-surface px-2 py-0.5 text-[10px] font-mono text-ink">
          {tier.model}
        </span>
      </div>
      <div className="space-y-2.5">
        <MeterBar label="RPM" used={tier.rpm_used} limit={tier.rpm_limit} />
        <MeterBar label="TPM" used={tier.tpm_used} limit={tier.tpm_limit} />
        <MeterBar label="RPD" used={tier.rpd_used} limit={tier.rpd_limit} />
      </div>
    </div>
  );
}

export function AdminTab({ matchId, scoreboard, recentBalls = [] }: AdminTabProps) {
  const [quota, setQuota] = useState<QuotaHealthResponse | null>(null);
  const [loadingQuota, setLoadingQuota] = useState(true);
  const [isRefreshing, setIsRefreshing] = useState(false);
  const [justRefreshed, setJustRefreshed] = useState(false);
  const [lastUpdated, setLastUpdated] = useState<string | null>(null);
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
        const waitMs = Math.max(0, 450 - (Date.now() - startTime));
        if (waitMs > 0) await new Promise((r) => setTimeout(r, waitMs));
        setJustRefreshed(true);
        if (refreshTimerRef.current) clearTimeout(refreshTimerRef.current);
        refreshTimerRef.current = setTimeout(() => setJustRefreshed(false), 1600);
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
      // Non-fatal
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
    <div className="space-y-4">
      {/* Simulation Controls */}
      <section className="kb-surface rounded-xl p-4 sm:p-5">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex items-center gap-2.5">
            <div className="flex h-9 w-9 items-center justify-center rounded-lg border border-primary-line bg-primary-tint text-primary">
              <ShieldCheck className="h-4 w-4" aria-hidden="true" />
            </div>
            <div>
              <h2 className="text-base font-bold text-ink">
                <TextEffect onceKey="admin-sim-heading">Match Simulator Control</TextEffect>
              </h2>
              <p className="text-xs text-muted">
                Stream deliveries automatically or trigger one on{" "}
                <code className="rounded border border-line bg-surface-subtle px-1.5 py-0.5 text-[11px] text-ink">
                  {matchId}
                </code>
              </p>
            </div>
          </div>

          <span
            className={`inline-flex items-center gap-1.5 rounded-full border px-3 py-1 text-[10px] font-semibold uppercase tracking-wider ${
              simRunning
                ? "border-primary-line bg-primary-tint text-primary"
                : "border-line bg-surface-subtle text-muted"
            }`}
          >
            <Radio className="h-3 w-3" aria-hidden="true" />
            <TextMorph>
              {simRunning === null
                ? "Checking..."
                : simRunning
                ? "Running"
                : "Paused"}
            </TextMorph>
          </span>
        </div>

        <div className="mt-4 grid grid-cols-1 gap-3 md:grid-cols-12">
          <div className="kb-surface-subtle md:col-span-7 rounded-xl p-3 flex flex-wrap items-center gap-2">
            <button
              type="button"
              onClick={() => void handleToggleAutoSim("start")}
              disabled={simBusy !== null || simRunning === true}
              className="kb-btn-primary inline-flex flex-1 min-w-[130px] items-center justify-center gap-2 rounded-lg px-4 py-2 text-sm font-semibold disabled:opacity-45 disabled:cursor-not-allowed"
            >
              {simBusy === "start" ? (
                <Loader2 className="h-4 w-4 animate-spin" />
              ) : (
                <Play className="h-4 w-4" />
              )}
              Start Stream
            </button>

            <button
              type="button"
              onClick={() => void handleToggleAutoSim("stop")}
              disabled={simBusy !== null || simRunning === false}
              className="inline-flex flex-1 min-w-[120px] items-center justify-center gap-2 rounded-lg border border-wicket-line bg-wicket-tint px-4 py-2 text-sm font-semibold text-wicket transition hover:bg-surface disabled:opacity-40 disabled:cursor-not-allowed"
            >
              {simBusy === "stop" ? (
                <Loader2 className="h-4 w-4 animate-spin" />
              ) : (
                <Pause className="h-4 w-4" />
              )}
              Pause Stream
            </button>
          </div>

          <div className="kb-surface-subtle md:col-span-5 rounded-xl px-4 py-3 flex items-center justify-between gap-3">
            <div>
              <p className="text-[10px] font-semibold uppercase tracking-wider text-muted">
                Score Snapshot
              </p>
              <p className="mt-0.5 text-lg font-bold text-ink tabular-nums">
                {scoreboard ? (
                  <>
                    <AnimatedNumber value={scoreboard.runs} />/
                    <AnimatedNumber value={scoreboard.wickets} />
                    <span className="ml-1.5 text-xs font-normal text-muted">
                      ({scoreboard.overs} ov)
                    </span>
                  </>
                ) : (
                  "—"
                )}
              </p>
            </div>
            <div className="text-right">
              <p className="text-[10px] font-semibold uppercase tracking-wider text-muted">
                Balls
              </p>
              <p className="mt-0.5 text-lg font-bold text-primary tabular-nums">
                <AnimatedNumber value={scoreboard?.last_seq ?? 0} />
              </p>
            </div>
          </div>
        </div>

        {/* Instant Delivery Triggers */}
        <div className="mt-4">
          <div className="mb-2 flex items-center gap-1.5 text-[11px] font-semibold uppercase tracking-wider text-muted">
            <Zap className="h-3.5 w-3.5 text-six" aria-hidden="true" />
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
                  className={`rounded-lg border px-3 py-2 text-left transition disabled:opacity-50 ${item.style}`}
                >
                  <div className="flex items-center justify-between gap-1">
                    <span className="text-sm font-bold">{item.label}</span>
                    {busy ? (
                      <Loader2 className="h-3.5 w-3.5 animate-spin" />
                    ) : (
                      <span className="text-xs font-mono opacity-80">{item.code}</span>
                    )}
                  </div>
                  <p className="text-[10px] opacity-80">{item.sub}</p>
                </button>
              );
            })}
          </div>
        </div>

        {simMessage && (
          <div className="mt-3.5 flex items-center gap-2 rounded-lg border border-primary-line bg-primary-tint px-3.5 py-2 text-xs text-primary">
            <CheckCircle2 className="h-4 w-4 shrink-0" aria-hidden="true" />
            <span>{simMessage}</span>
          </div>
        )}
        {simError && (
          <div className="mt-3.5 flex items-center gap-2 rounded-lg border border-wicket-line bg-wicket-tint px-3.5 py-2 text-xs text-wicket">
            <AlertCircle className="h-4 w-4 shrink-0" aria-hidden="true" />
            <span>{simError}</span>
          </div>
        )}

        {previewBalls.length > 0 && (
          <div className="mt-4 border-t border-line pt-3">
            <p className="mb-2 text-[10px] font-semibold uppercase tracking-wider text-muted">
              Latest Deliveries
            </p>
            <div className="flex flex-wrap gap-2">
              {previewBalls.map((ball) => {
                const badge = getBallBadge(ball);
                return (
                  <div
                    key={ball.seq}
                    className="kb-surface-subtle inline-flex items-center gap-2 rounded-full pl-1 pr-3 py-1"
                  >
                    <span
                      className={`inline-flex h-6 min-w-6 items-center justify-center rounded-full px-1.5 text-[11px] font-bold tabular-nums ${badge.className}`}
                    >
                      {badge.label}
                    </span>
                    <span className="text-[11px] text-ink tabular-nums">
                      {formatOverBall(ball)}{" "}
                      <span className="text-muted">{ball.batter}</span>
                    </span>
                  </div>
                );
              })}
            </div>
          </div>
        )}
      </section>

      {/* AI Quota Health */}
      <section className="kb-surface rounded-xl p-4 sm:p-5">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex items-center gap-2.5">
            <div className="flex h-9 w-9 items-center justify-center rounded-lg border border-primary-line bg-primary-tint text-primary">
              <Activity className="h-4 w-4" aria-hidden="true" />
            </div>
            <div>
              <h2 className="text-base font-bold text-ink">
                <TextEffect onceKey="admin-quota-heading">AI Quota Telemetry</TextEffect>
              </h2>
              <p className="text-[11px] text-muted tabular-nums">
                {lastUpdated ? `Last synced at ${lastUpdated}` : "Auto-syncing every 10s"}
              </p>
            </div>
          </div>

          <button
            type="button"
            onClick={() => void fetchQuota(true)}
            disabled={isRefreshing}
            className="inline-flex items-center gap-1.5 rounded-lg border border-line bg-surface px-3 py-1.5 text-xs font-medium text-ink transition hover:bg-surface-subtle disabled:opacity-70"
          >
            {justRefreshed && !isRefreshing ? (
              <Check className="h-3.5 w-3.5 text-primary" />
            ) : (
              <RefreshCw
                className={`h-3.5 w-3.5 text-muted ${isRefreshing ? "animate-spin" : ""}`}
              />
            )}
            <TextMorph>
              {isRefreshing
                ? "Refreshing..."
                : justRefreshed
                ? "Updated"
                : "Refresh"}
            </TextMorph>
          </button>
        </div>

        {quotaError && (
          <div className="mt-3.5 flex items-center gap-2 rounded-lg border border-wicket-line bg-wicket-tint px-3.5 py-2 text-xs text-wicket">
            <AlertCircle className="h-4 w-4 shrink-0" aria-hidden="true" />
            <span>{quotaError}</span>
          </div>
        )}

        {quota ? (
          <div className="mt-4 grid grid-cols-1 gap-3.5 md:grid-cols-3">
            <TierCard title="Tier 1 — Fast" tier={quota.tiers.tier1} />
            <TierCard title="Tier 2 — Balanced" tier={quota.tiers.tier2} />
            <TierCard title="Tier 3 — Heavy" tier={quota.tiers.tier3} />
          </div>
        ) : loadingQuota ? (
          <div className="mt-4 grid grid-cols-1 gap-3.5 md:grid-cols-3">
            {[1, 2, 3].map((i) => (
              <div
                key={i}
                className="kb-surface-subtle h-36 animate-pulse rounded-xl"
              />
            ))}
          </div>
        ) : null}
      </section>
    </div>
  );
}
