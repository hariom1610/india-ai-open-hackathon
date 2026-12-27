"use client";

import { Bell, BellOff, LogIn, LogOut, ShieldCheck, Wifi, WifiOff, RefreshCw } from "lucide-react";
import { getBallBadge } from "@/lib/ballFormat";
import type { Ball, ConnectionStatus, Scoreboard, UserProfile } from "@/lib/types";
import { ThemeSwitcher } from "./ThemeSwitcher";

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
        className="inline-flex items-center gap-1.5 rounded-full border border-emerald-500/40 bg-emerald-500/15 px-2.5 py-1 text-[11px] font-semibold uppercase tracking-wider text-emerald-300"
        aria-label="Connection status: Live"
      >
        <span className="relative flex h-2 w-2">
          <span className="absolute inline-flex h-full w-full animate-ping rounded-full bg-emerald-400 opacity-75" />
          <span className="relative inline-flex h-2 w-2 rounded-full bg-emerald-400" />
        </span>
        <Wifi className="h-3 w-3 hidden sm:inline" aria-hidden="true" />
        Live
      </span>
    );
  }

  if (status === "reconnecting") {
    return (
      <span
        className="inline-flex items-center gap-1.5 rounded-full border border-amber-500/40 bg-amber-500/15 px-2.5 py-1 text-[11px] font-semibold uppercase tracking-wider text-amber-300"
        aria-label="Connection status: Reconnecting"
      >
        <RefreshCw className="h-3 w-3 animate-spin" aria-hidden="true" />
        Reconnecting
      </span>
    );
  }

  return (
    <span
      className="inline-flex items-center gap-1.5 rounded-full border border-rose-500/40 bg-rose-500/15 px-2.5 py-1 text-[11px] font-semibold uppercase tracking-wider text-rose-300"
      aria-label="Connection status: Offline"
    >
      <WifiOff className="h-3 w-3" aria-hidden="true" />
      Offline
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
    <header className="glass-header sticky top-0 z-30">
      {/* Screen reader live score updates */}
      <div className="sr-only" aria-live="polite" aria-atomic="true">
        {scoreAnnouncement}
      </div>

      <div className="mx-auto max-w-5xl px-3 py-3 sm:px-6 sm:py-3.5">
        {/* Top bar: Brand, Status Pill, Alerts & Auth */}
        <div className="flex items-center justify-between gap-2">
          <div className="flex items-center gap-2.5 min-w-0">
            <div className="accent-btn flex h-9 w-9 shrink-0 items-center justify-center rounded-xl font-black text-sm tracking-tight">
              KB
            </div>
            <div className="min-w-0">
              <div className="flex items-center gap-2">
                <h1 className="truncate text-sm font-bold tracking-tight text-white sm:text-base">
                  Krikbuzz Live
                </h1>
                <StatusPill status={connectionStatus} />
              </div>
              <p className="truncate text-[11px] text-slate-400">
                {scoreboard
                  ? `${scoreboard.team_a} vs ${scoreboard.team_b} • Innings ${scoreboard.innings}`
                  : "Live T20 Match Center"}
              </p>
            </div>
          </div>

          <div className="flex items-center gap-1.5 sm:gap-2 shrink-0">
            <ThemeSwitcher />

            <button
              type="button"
              onClick={onToggleWicketAlerts}
              aria-pressed={wicketAlertsEnabled}
              title={
                wicketAlertsEnabled
                  ? "Wicket Alerts enabled"
                  : "Enable Wicket Alerts"
              }
              className={`inline-flex items-center gap-1.5 rounded-lg border px-2.5 py-1.5 text-xs font-medium transition focus:outline-none focus:ring-2 focus:ring-white/30 ${
                wicketAlertsEnabled
                  ? "accent-badge"
                  : "glass-subcard text-slate-300 hover:text-white"
              }`}
            >
              {wicketAlertsEnabled ? (
                <Bell className="h-3.5 w-3.5" aria-hidden="true" />
              ) : (
                <BellOff className="h-3.5 w-3.5" aria-hidden="true" />
              )}
              <span className="hidden sm:inline">
                {wicketAlertsEnabled ? "Alerts On" : "Wicket Alerts"}
              </span>
            </button>

            {user ? (
              <div className="flex items-center gap-1.5">
                <span className="hidden sm:inline-flex items-center gap-1 rounded-lg border border-slate-700/80 bg-slate-900/90 px-2.5 py-1.5 text-xs font-medium text-slate-200">
                  {user.role === "admin" && (
                    <ShieldCheck
                      className="h-3.5 w-3.5 text-amber-400"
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
                  className="inline-flex items-center gap-1 rounded-lg border border-slate-700 bg-slate-900/90 px-2.5 py-1.5 text-xs font-medium text-slate-300 transition hover:border-rose-500/40 hover:text-rose-200 focus:outline-none focus:ring-2 focus:ring-emerald-400/60"
                >
                  <LogOut className="h-3.5 w-3.5" aria-hidden="true" />
                  <span className="hidden md:inline">Sign out</span>
                </button>
              </div>
            ) : (
              <button
                type="button"
                onClick={onOpenAuth}
                className="accent-btn inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-bold focus:outline-none focus:ring-2 focus:ring-white/40"
              >
                <LogIn className="h-3.5 w-3.5" aria-hidden="true" />
                <span>Sign in</span>
              </button>
            )}
          </div>
        </div>

        {/* Main Score Row + Last 6 Balls */}
        <div className="mt-3 flex flex-col gap-2.5 sm:flex-row sm:items-center sm:justify-between">
          {scoreboard ? (
            <div className="flex flex-wrap items-baseline gap-x-4 gap-y-1">
              <div className="flex items-baseline gap-2">
                <span className="text-xs font-bold uppercase tracking-wider accent-text">
                  {scoreboard.batting_team}
                </span>
                <span className="text-3xl font-black tracking-tight text-white tabular-nums sm:text-4xl">
                  {scoreboard.runs}/{scoreboard.wickets}
                </span>
                <span className="text-sm font-medium text-slate-400 tabular-nums">
                  ({scoreboard.overs} ov)
                </span>
              </div>

              <div className="flex flex-wrap items-center gap-2 text-xs text-slate-200 tabular-nums">
                <span className="glass-subcard rounded-lg px-2.5 py-0.5">
                  CRR <strong className="text-white">{scoreboard.run_rate.toFixed(2)}</strong>
                </span>
                {scoreboard.target != null && (
                  <span className="rounded-md bg-sky-500/10 px-2 py-0.5 border border-sky-500/30 text-sky-200">
                    Target <strong>{scoreboard.target}</strong>
                  </span>
                )}
                {scoreboard.required_run_rate != null && (
                  <span className="rounded-md bg-amber-500/10 px-2 py-0.5 border border-amber-500/30 text-amber-200">
                    RRR <strong>{scoreboard.required_run_rate.toFixed(2)}</strong>
                  </span>
                )}
              </div>
            </div>
          ) : isLoading ? (
            <div className="flex items-center gap-3 animate-pulse">
              <div className="h-8 w-28 rounded-md bg-slate-800" />
              <div className="h-5 w-20 rounded-md bg-slate-800/70" />
              <div className="h-5 w-16 rounded-md bg-slate-800/70" />
            </div>
          ) : (
            <div className="flex items-baseline gap-2">
              <span className="text-2xl font-bold text-slate-200 tabular-nums">
                0/0
              </span>
              <span className="text-xs text-slate-400">
                Waiting for first delivery...
              </span>
            </div>
          )}

          {/* Last 6 balls strip */}
          <div className="flex items-center gap-2">
            <span className="text-[10px] font-semibold uppercase tracking-wider text-slate-500 shrink-0">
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
                      className={`animate-ball-pop inline-flex h-7 min-w-7 items-center justify-center rounded-full px-1.5 text-xs font-bold tabular-nums shadow-lg transition-transform hover:scale-110 ${badge.className}`}
                    >
                      {badge.label}
                    </span>
                  );
                })
              ) : (
                <span className="text-xs text-slate-500">—</span>
              )}
            </div>
          </div>
        </div>
      </div>
    </header>
  );
}
