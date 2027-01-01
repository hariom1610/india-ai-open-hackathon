"use client";

import {
  Bell,
  BellOff,
  LogIn,
  LogOut,
  RefreshCw,
  ShieldCheck,
  Wifi,
  WifiOff,
} from "lucide-react";
import { SlidingNumber } from "@/components/motion-primitives/sliding-number";
import { TextMorph } from "@/components/motion-primitives/text-morph";
import { getBallBadge } from "@/lib/ballFormat";
import type { Ball, ConnectionStatus, Scoreboard, UserProfile } from "@/lib/types";
import { OnceTextEffect } from "./OnceTextEffect";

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

function StatusBadge({ status }: { status: ConnectionStatus }) {
  if (status === "live") {
    return (
      <span
        className="inline-flex items-center gap-1.5 rounded-md border border-primary-line bg-primary-tint px-2 py-0.5 text-[11px] font-medium text-primary"
        aria-label="Connection status: Live"
      >
        <span
          className="kb-live-dot h-1.5 w-1.5 rounded-full bg-primary"
          aria-hidden="true"
        />
        <Wifi className="hidden h-3 w-3 sm:inline" strokeWidth={1.75} aria-hidden="true" />
        <TextMorph>Live</TextMorph>
      </span>
    );
  }

  if (status === "reconnecting") {
    return (
      <span
        className="inline-flex items-center gap-1.5 rounded-md border border-six-line bg-six-tint px-2 py-0.5 text-[11px] font-medium text-six"
        aria-label="Connection status: Reconnecting"
      >
        <RefreshCw className="h-3 w-3" strokeWidth={1.75} aria-hidden="true" />
        <TextMorph>Reconnecting</TextMorph>
      </span>
    );
  }

  return (
    <span
      className="inline-flex items-center gap-1.5 rounded-md border border-wicket-line bg-wicket-tint px-2 py-0.5 text-[11px] font-medium text-wicket"
      aria-label="Connection status: Offline"
    >
      <WifiOff className="h-3 w-3" strokeWidth={1.75} aria-hidden="true" />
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
    : "Waiting for live match score";

  return (
    <header className="kb-header sticky top-0 z-30">
      <div className="sr-only" aria-live="polite" aria-atomic="true">
        {scoreAnnouncement}
      </div>

      <div className="mx-auto w-full max-w-[1440px] px-4 py-3 sm:px-6 lg:px-8">
        {/* Top bar: Brand, Status, Alerts & Auth */}
        <div className="flex items-center justify-between gap-2">
          <div className="flex min-w-0 items-center gap-2.5">
            <div className="flex h-9 w-9 shrink-0 items-center justify-center rounded-xl bg-primary text-sm font-semibold tracking-tight text-on-accent">
              KB
            </div>
            <div className="min-w-0">
              <div className="flex flex-wrap items-center gap-2">
                <OnceTextEffect
                  as="h1"
                  onceKey="brand-title"
                  className="truncate text-[15px] font-semibold tracking-tight text-ink sm:text-base"
                >
                  Krikbuzz Live
                </OnceTextEffect>
                <StatusBadge status={connectionStatus} />
                <span className="hidden rounded-md border border-line bg-surface-subtle px-2 py-0.5 text-[11px] font-normal text-muted sm:inline-flex">
                  Simulated
                </span>
              </div>
              <p className="truncate text-xs text-muted">
                {scoreboard
                  ? `${scoreboard.team_a} vs ${scoreboard.team_b} · Innings ${scoreboard.innings}`
                  : "T20 match centre"}
              </p>
            </div>
          </div>

          <div className="flex shrink-0 items-center gap-1.5 sm:gap-2">
            <button
              type="button"
              onClick={onToggleWicketAlerts}
              aria-pressed={wicketAlertsEnabled}
              title={
                wicketAlertsEnabled
                  ? "Wicket alerts enabled"
                  : "Enable wicket alerts"
              }
              className={`inline-flex h-9 items-center gap-1.5 rounded-lg border px-2.5 text-xs font-medium transition-colors duration-150 ${
                wicketAlertsEnabled
                  ? "border-primary-line bg-primary-tint text-primary"
                  : "border-line bg-surface text-muted hover:bg-surface-subtle hover:text-ink"
              }`}
            >
              {wicketAlertsEnabled ? (
                <Bell className="h-4 w-4" strokeWidth={1.5} aria-hidden="true" />
              ) : (
                <BellOff className="h-4 w-4" strokeWidth={1.5} aria-hidden="true" />
              )}
              <span className="hidden sm:inline">
                <TextMorph>{wicketAlertsEnabled ? "Alerts on" : "Alerts"}</TextMorph>
              </span>
            </button>

            {user ? (
              <div className="flex items-center gap-1.5 sm:gap-2">
                <span className="hidden h-9 items-center gap-1.5 rounded-lg border border-line bg-surface-subtle px-3 text-xs font-medium text-ink md:inline-flex">
                  {user.role === "admin" && (
                    <ShieldCheck
                      className="h-4 w-4 text-primary"
                      strokeWidth={1.5}
                      aria-hidden="true"
                    />
                  )}
                  <span className="max-w-[140px] truncate">{user.name}</span>
                </span>
                <button
                  type="button"
                  onClick={onLogout}
                  title="Sign out"
                  aria-label="Sign out"
                  className="inline-flex h-9 items-center gap-1.5 rounded-lg border border-line bg-surface px-2.5 text-xs font-medium text-muted transition-colors duration-150 hover:border-wicket-line hover:text-wicket"
                >
                  <LogOut className="h-4 w-4" strokeWidth={1.5} aria-hidden="true" />
                  <span className="hidden sm:inline">Sign out</span>
                </button>
              </div>
            ) : (
              <button
                type="button"
                onClick={onOpenAuth}
                className="kb-btn-primary inline-flex h-9 items-center gap-1.5 rounded-lg px-3.5 text-xs font-medium"
              >
                <LogIn className="h-4 w-4" strokeWidth={1.5} aria-hidden="true" />
                <span>Sign in</span>
              </button>
            )}
          </div>
        </div>

        {/* Main Score Row + Last 6 Balls */}
        <div className="mt-3 flex flex-col gap-3 border-t border-line pt-3 sm:flex-row sm:items-center sm:justify-between">
          {scoreboard ? (
            <div className="flex flex-wrap items-baseline gap-x-5 gap-y-2">
              <div className="flex items-baseline gap-2.5">
                <span className="text-sm font-medium text-primary">
                  {scoreboard.batting_team}
                </span>
                <span className="inline-flex items-baseline text-3xl font-semibold tracking-tight text-ink tabular-nums sm:text-[34px]">
                  <SlidingNumber value={scoreboard.runs} />
                  <span className="mx-0.5 font-normal text-muted">/</span>
                  <SlidingNumber value={scoreboard.wickets} />
                </span>
                <span className="text-sm font-normal text-muted tabular-nums">
                  {scoreboard.overs} ov
                </span>
              </div>

              <div className="flex flex-wrap items-center gap-2 text-xs text-ink tabular-nums">
                <span className="inline-flex items-center gap-1 rounded-md border border-line bg-surface-subtle px-2.5 py-1">
                  <span className="text-muted">CRR</span>
                  <span className="font-medium text-ink">
                    <SlidingNumber value={scoreboard.run_rate} decimals={2} />
                  </span>
                </span>
                {scoreboard.target != null && (
                  <span className="inline-flex items-center gap-1 rounded-md border border-four-line bg-four-tint px-2.5 py-1 text-four">
                    <span>Target</span>
                    <span className="font-medium">
                      <SlidingNumber value={scoreboard.target} />
                    </span>
                  </span>
                )}
                {scoreboard.required_run_rate != null &&
                  scoreboard.status !== "completed" && (
                    <span className="inline-flex items-center gap-1 rounded-md border border-six-line bg-six-tint px-2.5 py-1 text-six">
                      <span>RRR</span>
                      <span className="font-medium">
                        <SlidingNumber
                          value={scoreboard.required_run_rate}
                          decimals={2}
                        />
                      </span>
                    </span>
                  )}
                {scoreboard.status === "completed" && scoreboard.result && (
                  <span
                    role="status"
                    className="rounded-md border border-primary-line bg-primary-tint px-2.5 py-1 font-medium text-primary"
                  >
                    {scoreboard.result}
                  </span>
                )}
              </div>
            </div>
          ) : isLoading ? (
            <div className="flex items-center gap-3">
              <div className="h-8 w-28 rounded-lg border border-line bg-surface-subtle" />
              <div className="h-6 w-20 rounded-md border border-line bg-surface-subtle" />
              <div className="h-6 w-16 rounded-md border border-line bg-surface-subtle" />
            </div>
          ) : (
            <div className="flex items-baseline gap-2.5">
              <span className="text-2xl font-semibold text-ink tabular-nums">
                0/0
              </span>
              <span className="text-xs text-muted">
                Waiting for first delivery
              </span>
            </div>
          )}

          {/* Last 6 balls strip */}
          <div className="flex items-center gap-2.5 overflow-x-auto pb-0.5 sm:pb-0">
            <span className="shrink-0 text-xs font-normal text-muted">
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
                      className={`inline-flex h-7 min-w-7 items-center justify-center rounded-full px-1.5 text-xs font-semibold tabular-nums ${badge.className}`}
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
