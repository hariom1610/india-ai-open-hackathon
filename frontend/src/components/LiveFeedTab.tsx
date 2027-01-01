"use client";

import { Activity, Clock, Trophy } from "lucide-react";
import { motion } from "motion/react";
import { SlidingNumber } from "@/components/motion-primitives/sliding-number";
import { formatOverBall, formatRelativeTime, getBallBadge } from "@/lib/ballFormat";
import type { Ball, Scoreboard, WsInningsSummaryEvent } from "@/lib/types";
import { OnceTextEffect } from "./OnceTextEffect";

interface LiveFeedTabProps {
  scoreboard: Scoreboard | null;
  balls: Ball[];
  liveBallSeqs: Set<number>;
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
  liveBallSeqs,
  inningsSummaries,
  isLoading,
}: LiveFeedTabProps) {
  const foursCount = balls.filter(
    (b) => (!scoreboard || b.innings === scoreboard.innings) && b.runs === 4
  ).length;
  const sixesCount = balls.filter(
    (b) => (!scoreboard || b.innings === scoreboard.innings) && b.runs === 6
  ).length;
  const extrasCount = balls
    .filter((b) => !scoreboard || b.innings === scoreboard.innings)
    .reduce((sum, b) => sum + b.extras, 0);

  return (
    <div className="grid grid-cols-1 gap-5 lg:grid-cols-12">
      {/* Main commentary column */}
      <div className="space-y-4 lg:col-span-8">
        {/* Mobile batters & bowler strip */}
        {scoreboard && (scoreboard.batters.length > 0 || scoreboard.bowler) && (
          <section
            aria-label="Current players at the crease"
            className="grid grid-cols-1 gap-3 sm:grid-cols-3 lg:hidden"
          >
            {scoreboard.batters.slice(0, 2).map((batter) => (
              <div
                key={batter.name}
                className="kb-surface flex items-center justify-between rounded-2xl px-4 py-3"
              >
                <div className="min-w-0">
                  <p className="flex items-center gap-1 text-xs font-medium text-ink">
                    <span className="truncate">{batter.name}</span>
                    {batter.on_strike && (
                      <>
                        <span
                          className="shrink-0 font-semibold text-primary"
                          title="On strike"
                          aria-hidden="true"
                        >
                          *
                        </span>
                        <span className="sr-only">(on strike)</span>
                      </>
                    )}
                  </p>
                  <p className="text-[11px] text-muted tabular-nums">
                    {batter.fours}×4 · {batter.sixes}×6
                  </p>
                </div>
                <div className="text-right tabular-nums">
                  <p className="text-base font-semibold text-ink">
                    {batter.runs}
                    <span className="ml-0.5 text-xs font-normal text-muted">
                      ({batter.balls})
                    </span>
                  </p>
                </div>
              </div>
            ))}

            {scoreboard.bowler && (
              <div className="kb-surface flex items-center justify-between rounded-2xl px-4 py-3">
                <div className="min-w-0">
                  <p className="truncate text-xs font-medium text-four">
                    {scoreboard.bowler.name}
                  </p>
                  <p className="text-[11px] text-muted">Bowling</p>
                </div>
                <div className="text-right tabular-nums">
                  <p className="text-base font-semibold text-ink">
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
              className="rounded-2xl border border-six-line bg-six-tint p-5"
            >
              <div className="flex items-center gap-2 text-six">
                <Trophy className="h-4 w-4 shrink-0" strokeWidth={1.5} aria-hidden="true" />
                <h3 className="text-xs font-semibold">
                  {`Innings ${summary.innings} highlights`}
                </h3>
              </div>
              <ul className="mt-3 space-y-2 text-sm leading-relaxed text-ink">
                {items.map((line, idx) => (
                  <li key={idx} className="flex items-start gap-2.5">
                    <span className="mt-2 h-1.5 w-1.5 shrink-0 rounded-full bg-six" />
                    <span>{line}</span>
                  </li>
                ))}
              </ul>
            </article>
          );
        })}

        {/* Loading Skeleton (static, no pulse loop) */}
        {isLoading && balls.length === 0 && (
          <div className="space-y-3" aria-label="Loading live feed">
            {[1, 2, 3, 4].map((i) => (
              <div key={i} className="kb-surface rounded-2xl p-4">
                <div className="flex items-center gap-3">
                  <div className="h-8 w-8 rounded-full border border-line bg-surface-subtle" />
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
          <div className="flex flex-col items-center justify-center rounded-2xl border border-dashed border-line bg-surface px-6 py-14 text-center">
            <div className="flex h-11 w-11 items-center justify-center rounded-xl border border-line bg-surface-subtle text-muted">
              <Activity className="h-5 w-5" strokeWidth={1.5} aria-hidden="true" />
            </div>
            <OnceTextEffect
              as="h3"
              onceKey="live-empty-title"
              className="mt-3 text-sm font-semibold text-ink"
            >
              No deliveries yet
            </OnceTextEffect>
            <p className="mt-1 max-w-sm text-xs text-muted">
              Ball-by-ball updates and commentary appear here automatically once the match begins.
            </p>
          </div>
        )}

        {/* Ball-by-ball stream */}
        <div className="space-y-2.5" aria-label="Ball by ball commentary feed">
          {balls.map((ball) => {
            const badge = getBallBadge(ball);
            const isHighlight = ball.is_wicket || ball.runs === 6 || ball.runs === 4;
            const shouldAnimate = liveBallSeqs.has(ball.seq);
            const borderClass = ball.is_wicket
              ? "border-wicket-line bg-wicket-tint"
              : ball.runs === 6
              ? "border-six-line bg-six-tint"
              : ball.runs === 4
              ? "border-four-line bg-four-tint"
              : "border-line bg-surface";

            const cardContent = (
              <div className="flex items-start gap-3.5">
                <div className="flex shrink-0 flex-col items-center gap-1 pt-0.5">
                  <span className="text-[11px] font-medium text-muted tabular-nums">
                    {formatOverBall(ball)}
                  </span>
                  <span
                    aria-label={badge.ariaLabel}
                    className={`inline-flex h-8 min-w-8 items-center justify-center rounded-full px-1.5 text-xs font-semibold tabular-nums ${badge.className}`}
                  >
                    {badge.label}
                  </span>
                </div>

                <div className="min-w-0 flex-1">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <p className="text-xs font-medium text-ink">
                      <span className="font-normal text-muted">{ball.bowler}</span>
                      <span className="mx-1.5 font-normal text-muted">to</span>
                      <span className="font-semibold">{ball.batter}</span>
                      {ball.is_wicket && ball.wicket_type && (
                        <span className="ml-2 rounded-md border border-wicket-line bg-surface px-1.5 py-0.5 text-[11px] font-medium text-wicket">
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
                    <p className="mt-1.5 inline-flex items-center gap-1.5 text-xs text-muted">
                      <Clock className="h-3.5 w-3.5 text-muted" strokeWidth={1.5} aria-hidden="true" />
                      {isHighlight
                        ? "Preparing highlight commentary"
                        : "Updating commentary"}
                    </p>
                  )}
                </div>
              </div>
            );

            if (shouldAnimate) {
              return (
                <motion.article
                  key={ball.seq}
                  initial={{ opacity: 0, y: -8 }}
                  animate={{ opacity: 1, y: 0 }}
                  transition={{ duration: 0.22, ease: [0.22, 1, 0.36, 1] }}
                  className={`rounded-2xl border p-4 ${borderClass}`}
                >
                  {cardContent}
                </motion.article>
              );
            }

            return (
              <article
                key={ball.seq}
                className={`rounded-2xl border p-4 ${borderClass}`}
              >
                {cardContent}
              </article>
            );
          })}
        </div>
      </div>

      {/* Desktop sticky Match Center sidebar */}
      <aside className="hidden lg:col-span-4 lg:block">
        <div className="sticky top-[132px] space-y-4">
          {scoreboard && (scoreboard.batters.length > 0 || scoreboard.bowler) && (
            <section
              aria-label="Players at the crease"
              className="kb-surface rounded-2xl p-5"
            >
              <h2 className="text-sm font-semibold text-ink">At the crease</h2>

              <div className="mt-3 divide-y divide-line">
                {scoreboard.batters.slice(0, 2).map((batter) => (
                  <div
                    key={batter.name}
                    className="flex items-center justify-between py-3 first:pt-0"
                  >
                    <div className="min-w-0">
                      <p className="flex items-center gap-1 text-sm font-medium text-ink">
                        <span className="truncate">{batter.name}</span>
                        {batter.on_strike && (
                          <>
                            <span
                              className="shrink-0 font-semibold text-primary"
                              title="On strike"
                              aria-hidden="true"
                            >
                              *
                            </span>
                            <span className="sr-only">(on strike)</span>
                          </>
                        )}
                      </p>
                      <p className="text-xs text-muted tabular-nums">
                        {batter.fours} fours · {batter.sixes} sixes
                      </p>
                    </div>
                    <div className="text-right tabular-nums">
                      <div className="text-lg font-semibold text-ink">
                        <SlidingNumber value={batter.runs} />
                        <span className="ml-1 text-xs font-normal text-muted">
                          ({batter.balls})
                        </span>
                      </div>
                    </div>
                  </div>
                ))}

                {scoreboard.bowler && (
                  <div className="flex items-center justify-between pt-3">
                    <div className="min-w-0">
                      <p className="truncate text-sm font-medium text-four">
                        {scoreboard.bowler.name}
                      </p>
                      <p className="text-xs text-muted">Current bowler</p>
                    </div>
                    <div className="text-right tabular-nums">
                      <p className="text-lg font-semibold text-ink">
                        {scoreboard.bowler.wickets}/{scoreboard.bowler.runs}
                      </p>
                      <p className="text-xs text-muted">
                        {scoreboard.bowler.overs} ov
                      </p>
                    </div>
                  </div>
                )}
              </div>
            </section>
          )}

          {scoreboard && (
            <section className="kb-surface rounded-2xl p-5">
              <h2 className="text-sm font-semibold text-ink">Innings snapshot</h2>
              <div className="mt-3 grid grid-cols-2 gap-3 tabular-nums">
                <div className="kb-surface-subtle rounded-xl p-3">
                  <p className="text-xs text-muted">Run rate</p>
                  <div className="mt-1 text-xl font-semibold text-ink">
                    <SlidingNumber value={scoreboard.run_rate} decimals={2} />
                  </div>
                </div>
                <div className="kb-surface-subtle rounded-xl p-3">
                  <p className="text-xs text-muted">Boundaries</p>
                  <p className="mt-1 text-xl font-semibold text-ink">
                    {foursCount + sixesCount}
                  </p>
                </div>
                <div className="kb-surface-subtle rounded-xl p-3">
                  <p className="text-xs text-muted">Fours / Sixes</p>
                  <p className="mt-1 text-sm font-semibold text-ink">
                    <span className="text-four">{foursCount}</span>
                    <span className="mx-1.5 text-muted">/</span>
                    <span className="text-six">{sixesCount}</span>
                  </p>
                </div>
                <div className="kb-surface-subtle rounded-xl p-3">
                  <p className="text-xs text-muted">Extras</p>
                  <p className="mt-1 text-sm font-semibold text-ink">
                    {extrasCount}
                  </p>
                </div>
              </div>
            </section>
          )}
        </div>
      </aside>
    </div>
  );
}
