"use client";

import { Bell, BellOff, LogIn, LogOut, ShieldCheck, Wifi, WifiOff, RefreshCw } from "lucide-react";
import { getBallBadge } from "@/lib/ballFormat";
import type { Ball, ConnectionStatus, Scoreboard, UserProfile } from "@/lib/types";
import { AnimatedNumber, TextEffect, TextMorph } from "./motion";

interface ScoreboardHeaderProps {
  scoreboard: Scoreboard | null;
  recentBalls: Ball[];
  connectionStatus: ConnectionStatus;
  user: UserProfile | null;
  wicketAlertsEnabled: boolean;
  onToggleWicketAlerts: () => void;
  onOpenAuth: () => void;
  onLogout: () => void;
  isLoading: boolean;
}

function StatusPill({ status }: { status: ConnectionStatus }) {
  if (status === "live") {
    return (
      <span
        className="inline-flex items-center gap-1.5 rounded-full border border-primary-line bg-primary-tint px-2.5 py-0.5 text-[11px] font-semibold uppercase tracking-wider text-primary"
        aria-label="Connection status: Live"
      >
        <span className="h-1.5 w-1.5 rounded-full bg-primary" aria-hidden="true" />
        <Wifi className="h-3 w-3 hidden sm:inline" aria-hidden="true" />
        <TextMorph>Live</TextMorph>
      </span>
    );
  }

  if (status === "reconnecting") {
    return (
      <span
        className="inline-flex items-center gap-1.5 rounded-full border border-six-line bg-six-tint px-2.5 py-0.5 text-[11px] font-semibold uppercase tracking-wider text-six"
        aria-label="Connection status: Reconnecting"
      >
        <RefreshCw className="h-3 w-3 animate-spin" aria-hidden="true" />
        <TextMorph>Reconnecting</TextMorph>
      </span>
    );
  }

  return (
    <span
      className="inline-flex items-center gap-1.5 rounded-full border border-wicket-line bg-wicket-tint px-2.5 py-0.5 text-[11px] font-semibold uppercase tracking-wider text-wicket"
      aria-label="Connection status: Offline"
    >
      <WifiOff className="h-3 w-3" aria-hidden="true" />
      <TextMorph>Offline</TextMorph>
    </span>
  );
}

export function ScoreboardHeader({
  scoreboard,
  recentBalls,
  connectionStatus,
  user,
  wicketAlertsEnabled,
  onToggleWicketAlerts,
  onOpenAuth,
  onLogout,
  isLoading,
}: ScoreboardHeaderProps) {
  const lastSix = [...recentBalls].slice(0, 6).reverse();

  const scoreAnnouncement = scoreboard
    ? `${scoreboard.batting_team} ${scoreboard.runs} for ${scoreboard.wickets} in ${scoreboard.overs} overs. Current run rate ${scoreboard.run_rate.toFixed(2)}.`
    : "Waiting for live match score.";

  return (
    <header className="kb-header sticky top-0 z-30">
      <div className="sr-only" aria-live="polite" aria-atomic="true">
        {scoreAnnouncement}
      </div>

      <div className="mx-auto max-w-5xl px-3 py-3 sm:px-6 sm:py-3.5">
        {/* Top bar: Brand, Status Pill, Alerts & Auth */}
        <div className="flex items-center justify-between gap-2">
          <div className="flex items-center gap-2.5 min-w-0">
            <div className="flex h-9 w-9 shrink-0 items-center justify-center rounded-lg bg-primary text-on-accent font-extrabold text-sm tracking-tight">
              KB
            </div>
            <div className="min-w-0">
              <div className="flex flex-wrap items-center gap-2">
                <TextEffect
                  as="h1"
                  onceKey="brand-title"
                  className="truncate text-sm font-bold tracking-tight text-ink sm:text-base"
                >
                  Krikbuzz Live
                </TextEffect>
                <StatusPill status={connectionStatus} />
                <span className="rounded-full border border-line bg-surface-subtle px-2 py-0.5 text-[10px] font-semibold uppercase tracking-wider text-muted">
                  Simulated
                </span>
              </div>
              <p className="truncate text-[11px] text-muted">
                {scoreboard
                  ? `${scoreboard.team_a} vs ${scoreboard.team_b} · Innings ${scoreboard.innings}`
                  : "T20 Match Centre"}
              </p>
            </div>
          </div>

          <div className="flex items-center gap-1.5 sm:gap-2 shrink-0">
            <button
              type="button"
              onClick={onToggleWicketAlerts}
              aria-pressed={wicketAlertsEnabled}
              title={
                wicketAlertsEnabled
                  ? "Wicket Alerts enabled"
                  : "Enable Wicket Alerts"
              }
              className={`inline-flex items-center gap-1.5 rounded-lg border px-2.5 py-1.5 text-xs font-medium transition ${
                wicketAlertsEnabled
                  ? "border-primary-line bg-primary-tint text-primary"
                  : "border-line bg-surface text-muted hover:text-ink hover:bg-surface-subtle"
              }`}
            >
              {wicketAlertsEnabled ? (
                <Bell className="h-3.5 w-3.5" aria-hidden="true" />
              ) : (
                <BellOff className="h-3.5 w-3.5" aria-hidden="true" />
              )}
              <span className="hidden sm:inline">
                <TextMorph>
                  {wicketAlertsEnabled ? "Alerts On" : "Alerts"}
                </TextMorph>
              </span>
            </button>

            {user ? (
              <div className="flex items-center gap-1.5">
                <span className="hidden sm:inline-flex items-center gap-1 rounded-lg border border-line bg-surface-subtle px-2.5 py-1.5 text-xs font-medium text-ink">
                  {user.role === "admin" && (
                    <ShieldCheck
                      className="h-3.5 w-3.5 text-primary"
                      aria-hidden="true"
                    />
                  )}
                  <span className="max-w-[110px] truncate">{user.name}</span>
                </span>
                <button
                  type="button"
                  onClick={onLogout}
                  title="Sign out"
                  aria-label="Sign out"
                  className="inline-flex items-center gap-1 rounded-lg border border-line bg-surface px-2.5 py-1.5 text-xs font-medium text-muted transition hover:border-wicket-line hover:text-wicket"
                >
                  <LogOut className="h-3.5 w-3.5" aria-hidden="true" />
                  <span className="hidden md:inline">Sign out</span>
                </button>
              </div>
            ) : (
              <button
                type="button"
                onClick={onOpenAuth}
                className="kb-btn-primary inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-semibold"
              >
                <LogIn className="h-3.5 w-3.5" aria-hidden="true" />
                <span>Sign in</span>
              </button>
            )}
          </div>
        </div>

        {/* Main Score Row + Last 6 Balls */}
        <div className="mt-3 flex flex-col gap-2.5 sm:flex-row sm:items-center sm:justify-between border-t border-line pt-3">
          {scoreboard ? (
            <div className="flex flex-wrap items-baseline gap-x-4 gap-y-1.5">
              <div className="flex items-baseline gap-2">
                <span className="text-xs font-bold uppercase tracking-wider text-primary">
                  {scoreboard.batting_team}
                </span>
                <span className="text-3xl font-extrabold tracking-tight text-ink tabular-nums sm:text-4xl">
                  <AnimatedNumber value={scoreboard.runs} />
                  <span className="mx-0.5 text-muted font-semibold">/</span>
                  <AnimatedNumber value={scoreboard.wickets} />
                </span>
                <span className="text-sm font-medium text-muted tabular-nums">
                  ({scoreboard.overs} ov)
                </span>
              </div>

              <div className="flex flex-wrap items-center gap-2 text-xs text-ink tabular-nums">
                <span className="rounded-md border border-line bg-surface-subtle px-2.5 py-0.5">
                  CRR{" "}
                  <strong>
                    <AnimatedNumber value={scoreboard.run_rate} decimals={2} />
                  </strong>
                </span>
                {scoreboard.target != null && (
                  <span className="rounded-md border border-four-line bg-four-tint px-2.5 py-0.5 text-four">
                    Target{" "}
                    <strong>
                      <AnimatedNumber value={scoreboard.target} />
                    </strong>
                  </span>
                )}
                {scoreboard.required_run_rate != null &&
                  scoreboard.status !== "completed" && (
                    <span className="rounded-md border border-six-line bg-six-tint px-2.5 py-0.5 text-six">
                      RRR{" "}
                      <strong>
                        <AnimatedNumber
                          value={scoreboard.required_run_rate}
                          decimals={2}
                        />
                      </strong>
                    </span>
                  )}
                {scoreboard.status === "completed" && scoreboard.result && (
                  <span
                    role="status"
                    className="rounded-md border border-primary-line bg-primary-tint px-2.5 py-0.5 font-semibold text-primary"
                  >
                    {scoreboard.result}
                  </span>
                )}
              </div>
            </div>
          ) : isLoading ? (
            <div className="flex items-center gap-3 animate-pulse">
              <div className="h-8 w-28 rounded-md bg-surface-subtle border border-line" />
              <div className="h-5 w-20 rounded-md bg-surface-subtle border border-line" />
              <div className="h-5 w-16 rounded-md bg-surface-subtle border border-line" />
            </div>
          ) : (
            <div className="flex items-baseline gap-2">
              <span className="text-2xl font-bold text-ink tabular-nums">
                0/0
              </span>
              <span className="text-xs text-muted">
                Waiting for first delivery...
              </span>
            </div>
          )}

          {/* Last 6 balls strip */}
          <div className="flex items-center gap-2 overflow-x-auto">
            <span className="text-[10px] font-semibold uppercase tracking-wider text-muted shrink-0">
              Last 6
            </span>
            <div
              className="flex items-center gap-1.5"
              aria-label="Last 6 deliveries"
            >
              {lastSix.length > 0 ? (
                lastSix.map((ball) => {
                  const badge = getBallBadge(ball);
                  return (
                    <span
                      key={ball.seq}
                      title={`${ball.over_num}.${ball.ball_in_over} — ${badge.ariaLabel}`}
                      aria-label={`${ball.over_num}.${ball.ball_in_over} ${badge.ariaLabel}`}
                      className={`inline-flex h-7 min-w-7 items-center justify-center rounded-full px-1.5 text-xs font-bold tabular-nums ${badge.className}`}
                    >
                      {badge.label}
                    </span>
                  );
                })
              ) : (
                <span className="text-xs text-muted">—</span>
              )}
            </div>
          </div>
        </div>
      </div>
    </header>
  );
}
