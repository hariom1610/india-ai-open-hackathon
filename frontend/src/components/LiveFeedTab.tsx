"use client";

import { Activity, Sparkles, Trophy } from "lucide-react";
import { formatOverBall, formatRelativeTime, getBallBadge } from "@/lib/ballFormat";
import type { Ball, Scoreboard, WsInningsSummaryEvent } from "@/lib/types";
import { TiltCard } from "./TiltCard";

interface LiveFeedTabProps {
  scoreboard: Scoreboard | null;
  balls: Ball[];
  inningsSummaries: WsInningsSummaryEvent[];
  isLoading: boolean;
}

function renderHighlights(highlights: Record<string, unknown> | string[]): string[] {
  if (Array.isArray(highlights)) {
    return highlights.map((item) => String(item));
  }
  return Object.entries(highlights).map(([key, value]) => {
    const label = key.replace(/_/g, " ");
    return `${label}: ${typeof value === "string" ? value : JSON.stringify(value)}`;
  });
}

export function LiveFeedTab({
  scoreboard,
  balls,
  inningsSummaries,
  isLoading,
}: LiveFeedTabProps) {
  return (
    <div className="space-y-4 animate-fade-up-3d">
      {/* Batters & Bowler strip */}
      {scoreboard && (scoreboard.batters.length > 0 || scoreboard.bowler) && (
        <section
          aria-label="Current players at the crease"
          className="grid grid-cols-1 gap-3 sm:grid-cols-3"
        >
          {scoreboard.batters.slice(0, 2).map((batter) => (
            <TiltCard key={batter.name} maxTilt={6}>
              <div className="glass-panel flex items-center justify-between rounded-2xl px-4 py-3 h-full">
                <div className="min-w-0">
                  <p className="truncate text-xs font-bold text-white">
                    {batter.name}
                    {batter.on_strike && (
                      <span className="ml-1 accent-text" title="On strike">
                        *
                      </span>
                    )}
                  </p>
                  <p className="text-[11px] text-slate-400 tabular-nums">
                    {batter.fours}×4 • {batter.sixes}×6
                  </p>
                </div>
                <div className="text-right tabular-nums">
                  <p className="text-base font-black text-white">
                    {batter.runs}
                    <span className="ml-0.5 text-xs font-normal text-slate-400">
                      ({batter.balls})
                    </span>
                  </p>
                </div>
              </div>
            </TiltCard>
          ))}

          {scoreboard.bowler && (
            <TiltCard maxTilt={6}>
              <div className="glass-panel flex items-center justify-between rounded-2xl px-4 py-3 h-full">
                <div className="min-w-0">
                  <p className="truncate text-xs font-bold text-sky-300">
                    {scoreboard.bowler.name}
                  </p>
                  <p className="text-[11px] text-slate-400">Bowling</p>
                </div>
                <div className="text-right tabular-nums">
                  <p className="text-base font-black text-white">
                    {scoreboard.bowler.wickets}/{scoreboard.bowler.runs}
                  </p>
                  <p className="text-[11px] text-slate-400">
                    {scoreboard.bowler.overs} ov
                  </p>
                </div>
              </div>
            </TiltCard>
          )}
        </section>
      )}

      {/* Innings summary highlight cards */}
      {inningsSummaries.map((summary) => {
        const items = renderHighlights(summary.highlights);
        return (
          <article
            key={`summary-${summary.innings}`}
            className="rounded-2xl border border-amber-500/35 bg-gradient-to-br from-amber-500/10 via-slate-900 to-slate-900 p-4"
          >
            <div className="flex items-center gap-2 text-amber-300">
              <Trophy className="h-4 w-4 shrink-0" aria-hidden="true" />
              <h3 className="text-sm font-bold uppercase tracking-wider">
                Innings {summary.innings} Highlights
              </h3>
            </div>
            <ul className="mt-2.5 space-y-1.5 text-xs text-slate-200 leading-relaxed">
              {items.map((line, idx) => (
                <li key={idx} className="flex items-start gap-2">
                  <span className="mt-1.5 h-1.5 w-1.5 shrink-0 rounded-full bg-amber-400" />
                  <span>{line}</span>
                </li>
              ))}
            </ul>
          </article>
        );
      })}

      {/* Loading Skeleton */}
      {isLoading && balls.length === 0 && (
        <div className="space-y-3" aria-label="Loading live feed">
          {[1, 2, 3, 4].map((i) => (
            <div
              key={i}
              className="animate-pulse rounded-2xl border border-slate-800 bg-slate-900/70 p-4"
            >
              <div className="flex items-center gap-3">
                <div className="h-9 w-9 rounded-full bg-slate-800" />
                <div className="flex-1 space-y-2">
                  <div className="h-3.5 w-44 rounded bg-slate-800" />
                  <div className="h-3 w-full rounded bg-slate-800/70" />
                </div>
              </div>
            </div>
          ))}
        </div>
      )}

      {/* Empty state */}
      {!isLoading && balls.length === 0 && (
        <div className="flex flex-col items-center justify-center rounded-2xl border border-dashed border-slate-700/80 bg-slate-900/50 px-6 py-12 text-center">
          <div className="flex h-12 w-12 items-center justify-center rounded-full bg-slate-800 text-slate-400">
            <Activity className="h-6 w-6" aria-hidden="true" />
          </div>
          <h3 className="mt-3 text-sm font-semibold text-white">
            No deliveries yet
          </h3>
          <p className="mt-1 max-w-sm text-xs text-slate-400">
            Ball-by-ball updates and live AI commentary will appear here automatically as soon as the match begins.
          </p>
        </div>
      )}

      {/* Ball-by-ball stream (reverse chronological) */}
      <div className="space-y-2.5" aria-label="Ball by ball commentary feed">
        {balls.map((ball) => {
          const badge = getBallBadge(ball);
          const isHighlight = ball.is_wicket || ball.runs === 6 || ball.runs === 4;
          const borderClass = ball.is_wicket
            ? "glass-panel !border-rose-400/45 shadow-[0_0_24px_-8px_rgba(244,63,94,0.35)]"
            : ball.runs === 6
            ? "glass-panel !border-emerald-400/45 shadow-[0_0_24px_-8px_rgba(16,185,129,0.35)]"
            : ball.runs === 4
            ? "glass-panel !border-sky-400/45 shadow-[0_0_24px_-8px_rgba(56,189,248,0.3)]"
            : "glass-panel";

          return (
            <article
              key={ball.seq}
              className={`animate-fade-up-3d rounded-2xl p-3.5 sm:p-4 ${borderClass}`}
            >
              <div className="flex items-start gap-3">
                <div className="flex flex-col items-center gap-1 shrink-0 pt-0.5">
                  <span className="text-[11px] font-bold text-slate-400 tabular-nums">
                    {formatOverBall(ball)}
                  </span>
                  <span
                    aria-label={badge.ariaLabel}
                    className={`inline-flex h-8 min-w-8 items-center justify-center rounded-full px-1.5 text-xs font-extrabold tabular-nums ${badge.className}`}
                  >
                    {badge.label}
                  </span>
                </div>

                <div className="min-w-0 flex-1">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <p className="text-xs font-semibold text-slate-200">
                      <span className="text-slate-400">{ball.bowler}</span>
                      <span className="mx-1.5 text-slate-600">to</span>
                      <span className="text-white">{ball.batter}</span>
                      {ball.is_wicket && ball.wicket_type && (
                        <span className="ml-2 rounded-md bg-rose-500/20 px-1.5 py-0.5 text-[10px] font-bold uppercase tracking-wide text-rose-300">
                          {ball.wicket_type}
                        </span>
                      )}
                    </p>
                    <span className="text-[11px] text-slate-500 tabular-nums">
                      {formatRelativeTime(ball.created_at)}
                    </span>
                  </div>

                  {ball.commentary ? (
                    <p className="mt-1.5 text-sm leading-relaxed text-slate-100">
                      {ball.commentary}
                    </p>
                  ) : (
                    <p className="mt-1.5 inline-flex items-center gap-1.5 text-xs text-slate-400 italic">
                      <Sparkles className="h-3.5 w-3.5 text-emerald-400/70 animate-pulse" />
                      {isHighlight
                        ? "Generating AI highlight commentary..."
                        : "Waiting for commentary update..."}
                    </p>
                  )}
                </div>
              </div>
            </article>
          );
        })}
      </div>
    </div>
  );
}
