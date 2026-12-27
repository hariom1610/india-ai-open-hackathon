"use client";

import { Activity, Sparkles, Trophy } from "lucide-react";
import { formatOverBall, formatRelativeTime, getBallBadge } from "@/lib/ballFormat";
import type { Ball, Scoreboard, WsInningsSummaryEvent } from "@/lib/types";
import { TextEffect } from "./motion";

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
  if (Array.isArray(highlights.bullets)) {
    return highlights.bullets.map((item) => String(item));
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
    <div className="space-y-4">
      {/* Batters & Bowler strip */}
      {scoreboard && (scoreboard.batters.length > 0 || scoreboard.bowler) && (
        <section
          aria-label="Current players at the crease"
          className="grid grid-cols-1 gap-3 sm:grid-cols-3"
        >
          {scoreboard.batters.slice(0, 2).map((batter) => (
            <div
              key={batter.name}
              className="kb-surface flex items-center justify-between rounded-xl px-4 py-3"
            >
              <div className="min-w-0">
                <p className="truncate text-xs font-semibold text-ink">
                  {batter.name}
                  {batter.on_strike && (
                    <span className="ml-1 text-primary font-bold" title="On strike">
                      *
                    </span>
                  )}
                </p>
                <p className="text-[11px] text-muted tabular-nums">
                  {batter.fours}×4 · {batter.sixes}×6
                </p>
              </div>
              <div className="text-right tabular-nums">
                <p className="text-base font-bold text-ink">
                  {batter.runs}
                  <span className="ml-0.5 text-xs font-normal text-muted">
                    ({batter.balls})
                  </span>
                </p>
              </div>
            </div>
          ))}

          {scoreboard.bowler && (
            <div className="kb-surface flex items-center justify-between rounded-xl px-4 py-3">
              <div className="min-w-0">
                <p className="truncate text-xs font-semibold text-four">
                  {scoreboard.bowler.name}
                </p>
                <p className="text-[11px] text-muted">Bowling</p>
              </div>
              <div className="text-right tabular-nums">
                <p className="text-base font-bold text-ink">
                  {scoreboard.bowler.wickets}/{scoreboard.bowler.runs}
                </p>
                <p className="text-[11px] text-muted">
                  {scoreboard.bowler.overs} ov
                </p>
              </div>
            </div>
          )}
        </section>
      )}

      {/* Innings summary highlight cards */}
      {inningsSummaries.map((summary) => {
        const items = renderHighlights(summary.highlights);
        return (
          <article
            key={`summary-${summary.innings}`}
            className="rounded-xl border border-six-line bg-six-tint p-4"
          >
            <div className="flex items-center gap-2 text-six">
              <Trophy className="h-4 w-4 shrink-0" aria-hidden="true" />
              <TextEffect
                as="h3"
                onceKey={`innings-summary-${summary.innings}`}
                className="text-xs font-bold uppercase tracking-wider"
              >
                {`Innings ${summary.innings} Highlights`}
              </TextEffect>
            </div>
            <ul className="mt-2.5 space-y-1.5 text-xs text-ink leading-relaxed">
              {items.map((line, idx) => (
                <li key={idx} className="flex items-start gap-2">
                  <span className="mt-1.5 h-1.5 w-1.5 shrink-0 rounded-full bg-six" />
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
              className="kb-surface animate-pulse rounded-xl p-4"
            >
              <div className="flex items-center gap-3">
                <div className="h-8 w-8 rounded-full bg-surface-subtle border border-line" />
                <div className="flex-1 space-y-2">
                  <div className="h-3.5 w-44 rounded bg-surface-subtle" />
                  <div className="h-3 w-full rounded bg-surface-subtle" />
                </div>
              </div>
            </div>
          ))}
        </div>
      )}

      {/* Empty state */}
      {!isLoading && balls.length === 0 && (
        <div className="flex flex-col items-center justify-center rounded-xl border border-dashed border-line bg-surface px-6 py-12 text-center">
          <div className="flex h-11 w-11 items-center justify-center rounded-full border border-line bg-surface-subtle text-muted">
            <Activity className="h-5 w-5" aria-hidden="true" />
          </div>
          <TextEffect
            as="h3"
            onceKey="live-empty-title"
            className="mt-3 text-sm font-semibold text-ink"
          >
            No deliveries yet
          </TextEffect>
          <p className="mt-1 max-w-sm text-xs text-muted">
            Ball-by-ball updates and commentary will appear here automatically as soon as the match begins.
          </p>
        </div>
      )}

      {/* Ball-by-ball stream */}
      <div className="space-y-2.5" aria-label="Ball by ball commentary feed">
        {balls.map((ball) => {
          const badge = getBallBadge(ball);
          const isHighlight = ball.is_wicket || ball.runs === 6 || ball.runs === 4;
          const borderClass = ball.is_wicket
            ? "border-wicket-line bg-wicket-tint"
            : ball.runs === 6
            ? "border-six-line bg-six-tint"
            : ball.runs === 4
            ? "border-four-line bg-four-tint"
            : "border-line bg-surface";

          return (
            <article
              key={ball.seq}
              className={`rounded-xl border p-3.5 sm:p-4 ${borderClass}`}
            >
              <div className="flex items-start gap-3">
                <div className="flex flex-col items-center gap-1 shrink-0 pt-0.5">
                  <span className="text-[11px] font-semibold text-muted tabular-nums">
                    {formatOverBall(ball)}
                  </span>
                  <span
                    aria-label={badge.ariaLabel}
                    className={`inline-flex h-8 min-w-8 items-center justify-center rounded-full px-1.5 text-xs font-bold tabular-nums ${badge.className}`}
                  >
                    {badge.label}
                  </span>
                </div>

                <div className="min-w-0 flex-1">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <p className="text-xs font-semibold text-ink">
                      <span className="text-muted font-medium">{ball.bowler}</span>
                      <span className="mx-1.5 text-muted font-normal">to</span>
                      <span>{ball.batter}</span>
                      {ball.is_wicket && ball.wicket_type && (
                        <span className="ml-2 rounded border border-wicket-line bg-surface px-1.5 py-0.5 text-[10px] font-bold uppercase tracking-wide text-wicket">
                          {ball.wicket_type}
                        </span>
                      )}
                    </p>
                    <span className="text-[11px] text-muted tabular-nums">
                      {formatRelativeTime(ball.created_at)}
                    </span>
                  </div>

                  {ball.commentary ? (
                    <p className="mt-1.5 text-sm leading-relaxed text-ink">
                      {ball.commentary}
                    </p>
                  ) : (
                    <p className="mt-1.5 inline-flex items-center gap-1.5 text-xs text-muted italic">
                      <Sparkles className="h-3.5 w-3.5 text-primary" aria-hidden="true" />
                      {isHighlight
                        ? "Preparing highlight commentary..."
                        : "Updating commentary..."}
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
