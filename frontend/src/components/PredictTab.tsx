"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import {
  AlertCircle,
  Check,
  CheckCircle2,
  Clock,
  Flame,
  Loader2,
  Lock,
  Medal,
  RefreshCw,
  Target,
  Trophy,
} from "lucide-react";
import { ApiError, api } from "@/lib/api";
import { getBallBadge } from "@/lib/ballFormat";
import type {
  Ball,
  InningsNumber,
  LeaderboardEntry,
  PredictionBucket,
  PredictionRecord,
  Scoreboard,
  UserProfile,
} from "@/lib/types";
import { AnimatedNumber, TextEffect, TextMorph } from "./motion";

interface PredictTabProps {
  matchId: string;
  scoreboard: Scoreboard | null;
  balls?: Ball[];
  leaderboard: LeaderboardEntry[];
  user: UserProfile | null;
  onRequireAuth: () => void;
  onLeaderboardRefresh: (entries: LeaderboardEntry[]) => void;
}

const BUCKETS: { value: PredictionBucket; label: string; hint: string }[] = [
  { value: "0-5", label: "0–5 Runs", hint: "Tight over" },
  { value: "6-10", label: "6–10 Runs", hint: "Steady pace" },
  { value: "11+", label: "11+ Runs", hint: "Big over" },
];

function bucketForRuns(total: number): PredictionBucket {
  if (total <= 5) return "0-5";
  if (total <= 10) return "6-10";
  return "11+";
}

export function PredictTab({
  matchId,
  scoreboard,
  balls = [],
  leaderboard,
  user,
  onRequireAuth,
  onLeaderboardRefresh,
}: PredictTabProps) {
  const currentInnings: InningsNumber = scoreboard?.innings ?? 1;
  const predictionsOpen = scoreboard?.predictions_open ?? true;
  const serverOpenInnings: InningsNumber = scoreboard?.open_prediction_innings ?? currentInnings;
  const serverOpenOver: number = scoreboard?.open_prediction_over ?? 0;
  const minPredictableOver = serverOpenInnings === currentInnings ? serverOpenOver : 0;

  const [innings, setInnings] = useState<InningsNumber>(serverOpenInnings);
  const [overNum, setOverNum] = useState<number>(serverOpenOver);
  const [bucket, setBucket] = useState<PredictionBucket>("6-10");
  const [submitting, setSubmitting] = useState(false);
  const [justLocked, setJustLocked] = useState(false);
  const [error, setError] = useState<{ status?: number; message: string } | null>(null);
  const [success, setSuccess] = useState<string | null>(null);

  const [myPredictions, setMyPredictions] = useState<PredictionRecord[]>([]);
  const [loadingPreds, setLoadingPreds] = useState(false);

  const [lbScope, setLbScope] = useState<"match" | "all">("match");
  const [allTimeLb, setAllTimeLb] = useState<LeaderboardEntry[]>([]);
  const [loadingLb, setLoadingLb] = useState(false);
  const [justRefreshedLb, setJustRefreshedLb] = useState(false);
  const lbTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const lockTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);

  useEffect(() => {
    setInnings(serverOpenInnings);
  }, [serverOpenInnings]);

  useEffect(() => {
    if (innings === serverOpenInnings && overNum < serverOpenOver) {
      setOverNum(serverOpenOver);
    }
  }, [innings, serverOpenInnings, serverOpenOver, overNum]);

  const fetchMyPredictions = useCallback(async () => {
    if (!user) {
      setMyPredictions([]);
      return;
    }
    setLoadingPreds(true);
    try {
      const res = await api.getMyPredictions(matchId);
      setMyPredictions(res.predictions);
    } catch {
      // Non-fatal
    } finally {
      setLoadingPreds(false);
    }
  }, [matchId, user]);

  useEffect(() => {
    void fetchMyPredictions();
  }, [fetchMyPredictions]);

  useEffect(() => {
    if (user && leaderboard.length > 0) {
      void fetchMyPredictions();
    }
  }, [leaderboard, user, fetchMyPredictions]);

  const legalBallsCount = scoreboard?.legal_balls ?? 0;
  useEffect(() => {
    if (user && legalBallsCount > 0 && legalBallsCount % 6 === 0) {
      const t = setTimeout(() => {
        void fetchMyPredictions();
      }, 600);
      return () => clearTimeout(t);
    }
  }, [legalBallsCount, user, fetchMyPredictions]);

  useEffect(() => {
    return () => {
      if (lbTimerRef.current) clearTimeout(lbTimerRef.current);
      if (lockTimerRef.current) clearTimeout(lockTimerRef.current);
    };
  }, []);

  const refreshLeaderboard = async (isManual = false, scopeOverride?: "match" | "all") => {
    const scope = scopeOverride ?? lbScope;
    const start = Date.now();
    setLoadingLb(true);
    setJustRefreshedLb(false);
    try {
      const [lbRes, allRes] = await Promise.all([
        api.getLeaderboard(matchId),
        scope === "all" ? api.getAllTimeLeaderboard() : Promise.resolve(null),
        fetchMyPredictions(),
      ]);
      onLeaderboardRefresh(lbRes.leaderboard);
      if (allRes) {
        setAllTimeLb(allRes.leaderboard);
      }
      if (isManual) {
        const wait = Math.max(0, 450 - (Date.now() - start));
        if (wait > 0) await new Promise((r) => setTimeout(r, wait));
        setJustRefreshedLb(true);
        if (lbTimerRef.current) clearTimeout(lbTimerRef.current);
        lbTimerRef.current = setTimeout(() => setJustRefreshedLb(false), 1600);
      }
    } catch {
      // Keep current cached leaderboard
    } finally {
      setLoadingLb(false);
    }
  };

  useEffect(() => {
    if (lbScope === "all") {
      void refreshLeaderboard(false, "all");
    }
  }, [lbScope]); // eslint-disable-line react-hooks/exhaustive-deps

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    setSuccess(null);

    if (!user) {
      onRequireAuth();
      return;
    }

    setSubmitting(true);
    try {
      const created = await api.createPrediction(matchId, {
        innings,
        over: overNum,
        bucket,
      });
      setMyPredictions((prev) => [
        created,
        ...prev.filter((p) => p.id !== created.id),
      ]);
      setSuccess(
        `Locked in! Predicted ${bucket} runs for Innings ${innings}, Over ${overNum} (balls ${overNum}.1–${overNum}.6).`
      );
      setJustLocked(true);
      if (lockTimerRef.current) clearTimeout(lockTimerRef.current);
      lockTimerRef.current = setTimeout(() => setJustLocked(false), 1800);
      setOverNum((prev) => Math.min(19, prev + 1));
    } catch (err) {
      if (err instanceof ApiError) {
        if (err.status === 401) onRequireAuth();
        setError({
          status: err.status,
          message: err.message || "Could not submit prediction.",
        });
      } else {
        setError({ message: "Network error while submitting prediction." });
      }
    } finally {
      setSubmitting(false);
    }
  };

  const activeLeaderboard = lbScope === "all" ? allTimeLb : leaderboard;

  const myRank = user
    ? activeLeaderboard.find(
        (e) => e.is_self || (e.user_id && e.user_id === user.id)
      ) ?? null
    : null;

  const quickOvers = [
    { label: "Next", over: minPredictableOver },
    { label: "+1", over: Math.min(19, minPredictableOver + 1) },
    { label: "+2", over: Math.min(19, minPredictableOver + 2) },
  ].filter(
    (item, idx, arr) => arr.findIndex((x) => x.over === item.over) === idx
  );

  return (
    <div className="space-y-4">
      <div className="grid grid-cols-1 gap-4 lg:grid-cols-12">
        {/* Prediction Card */}
        <section className="kb-surface lg:col-span-5 rounded-xl p-4 sm:p-5">
          <div className="flex items-center justify-between gap-2">
            <div>
              <h2 className="flex items-center gap-2 text-base font-bold text-ink">
                <Target className="h-4 w-4 text-primary" aria-hidden="true" />
                <TextEffect onceKey="predict-heading">Predict the Over</TextEffect>
              </h2>
              <p className="text-xs text-muted">
                Exact = <strong className="text-primary">+10 pts</strong> · Adjacent ={" "}
                <strong className="text-six">+3 pts</strong>
              </p>
            </div>
            <span className="rounded-full border border-primary-line bg-primary-tint px-2.5 py-0.5 text-[10px] font-semibold uppercase tracking-wider text-primary tabular-nums">
              {scoreboard ? `${scoreboard.overs} ov` : "Live"}
            </span>
          </div>

          {/* Server-authoritative prediction window status */}
          <div
            role="status"
            className={`mt-3 rounded-lg border px-3 py-2 text-xs ${
              predictionsOpen
                ? "border-primary-line bg-primary-tint text-primary"
                : "border-line bg-surface-subtle text-muted"
            }`}
          >
            {predictionsOpen ? (
              <span>
                Open now:{" "}
                <strong className="tabular-nums">
                  Inn {serverOpenInnings} · Over {serverOpenOver}
                </strong>{" "}
                — locks at the first delivery of Over {serverOpenOver} (including wides &amp; no-balls).
              </span>
            ) : (
              <span>
                Predictions are closed for this match.
              </span>
            )}
          </div>

          <form onSubmit={handleSubmit} className="mt-4 space-y-4">
            <div className="grid grid-cols-2 gap-3">
              <div>
                <label
                  htmlFor="pred-innings"
                  className="mb-1 block text-xs font-medium text-ink"
                >
                  Innings
                </label>
                <select
                  id="pred-innings"
                  value={innings}
                  onChange={(e) =>
                    setInnings(Number(e.target.value) as InningsNumber)
                  }
                  className="w-full rounded-lg border border-line bg-surface px-3 py-2 text-sm text-ink focus:border-primary"
                >
                  <option value={1}>Innings 1</option>
                  <option value={2}>Innings 2</option>
                </select>
              </div>
              <div>
                <label
                  htmlFor="pred-over"
                  className="mb-1 block text-xs font-medium text-ink"
                >
                  Over (0–19)
                </label>
                <input
                  id="pred-over"
                  type="number"
                  min={innings === currentInnings ? minPredictableOver : 0}
                  max={19}
                  value={overNum}
                  onChange={(e) =>
                    setOverNum(
                      Math.max(0, Math.min(19, Number(e.target.value) || 0))
                    )
                  }
                  className="w-full rounded-lg border border-line bg-surface px-3 py-2 text-sm text-ink tabular-nums focus:border-primary"
                />
              </div>
            </div>

            <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-line bg-surface-subtle px-3 py-2 text-[11px]">
              <span className="text-muted tabular-nums">
                Over balls:{" "}
                <strong className="text-ink">
                  {overNum}.1 – {overNum}.6
                </strong>
              </span>
              <div className="flex items-center gap-1">
                {quickOvers.map((item) => (
                  <button
                    key={item.over}
                    type="button"
                    onClick={() => {
                      setInnings(currentInnings);
                      setOverNum(item.over);
                    }}
                    className={`rounded border px-2 py-0.5 font-semibold tabular-nums transition ${
                      overNum === item.over && innings === currentInnings
                        ? "border-primary bg-primary text-on-accent"
                        : "border-line bg-surface text-muted hover:text-ink"
                    }`}
                  >
                    {item.label} ({item.over})
                  </button>
                ))}
              </div>
            </div>

            <div>
              <span className="mb-1.5 block text-xs font-medium text-ink">
                Runs Bucket
              </span>
              <div className="grid grid-cols-3 gap-2">
                {BUCKETS.map((item) => {
                  const selected = bucket === item.value;
                  return (
                    <button
                      key={item.value}
                      type="button"
                      onClick={() => setBucket(item.value)}
                      aria-pressed={selected}
                      className={`rounded-lg border p-2.5 text-center transition ${
                        selected
                          ? "border-primary bg-primary-tint text-primary"
                          : "border-line bg-surface text-muted hover:text-ink hover:bg-surface-subtle"
                      }`}
                    >
                      <div className="text-xs font-bold tabular-nums">
                        {item.label}
                      </div>
                      <div className="mt-0.5 text-[10px] opacity-80">
                        {item.hint}
                      </div>
                    </button>
                  );
                })}
              </div>
            </div>

            {error && (
              <div
                role="alert"
                className="flex items-start gap-2 rounded-lg border border-wicket-line bg-wicket-tint px-3 py-2.5 text-xs text-wicket"
              >
                <AlertCircle className="h-4 w-4 shrink-0 mt-0.5" aria-hidden="true" />
                <span>
                  {error.status === 409 && (
                    <strong className="mr-1">[Locked]</strong>
                  )}
                  {error.message}
                </span>
              </div>
            )}

            {success && (
              <div
                role="status"
                className="flex items-start gap-2 rounded-lg border border-primary-line bg-primary-tint px-3 py-2.5 text-xs text-primary"
              >
                <CheckCircle2 className="h-4 w-4 shrink-0 mt-0.5" aria-hidden="true" />
                <span>{success}</span>
              </div>
            )}

            {user ? (
              <button
                type="submit"
                disabled={submitting || !predictionsOpen}
                className="kb-btn-primary inline-flex w-full items-center justify-center gap-2 rounded-lg px-4 py-2.5 text-sm font-semibold disabled:opacity-60"
              >
                {submitting && <Loader2 className="h-4 w-4 animate-spin" />}
                {justLocked && !submitting && <Check className="h-4 w-4" />}
                <TextMorph>
                  {!predictionsOpen
                    ? "Predictions Closed"
                    : submitting
                    ? "Locking..."
                    : justLocked
                    ? "Locked"
                    : "Lock Prediction"}
                </TextMorph>
              </button>
            ) : (
              <button
                type="button"
                onClick={onRequireAuth}
                className="inline-flex w-full items-center justify-center gap-2 rounded-lg border border-primary-line bg-primary-tint py-2.5 text-sm font-semibold text-primary transition hover:bg-surface-subtle"
              >
                <Lock className="h-4 w-4" aria-hidden="true" />
                Sign in to Predict
              </button>
            )}
          </form>
        </section>

        {/* Leaderboard */}
        <section className="kb-surface lg:col-span-7 rounded-xl p-4 sm:p-5 flex flex-col">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex flex-wrap items-center gap-2">
              <Trophy className="h-4 w-4 text-six" aria-hidden="true" />
              <h2 className="text-base font-bold text-ink">
                <TextEffect onceKey="leaderboard-heading">Live Leaderboard</TextEffect>
              </h2>
              {myRank && (
                <span className="rounded-full border border-primary-line bg-primary-tint px-2 py-0.5 text-[10px] font-semibold text-primary tabular-nums">
                  Rank #{myRank.rank} · <AnimatedNumber value={myRank.points} /> pts
                </span>
              )}
            </div>
            <div className="flex items-center gap-2">
              <div className="inline-flex rounded-lg border border-line bg-surface-subtle p-0.5 text-[11px] font-semibold">
                <button
                  type="button"
                  onClick={() => setLbScope("match")}
                  className={`rounded-md px-2.5 py-1 transition ${
                    lbScope === "match"
                      ? "bg-surface text-ink border border-line"
                      : "text-muted hover:text-ink"
                  }`}
                >
                  This Match
                </button>
                <button
                  type="button"
                  onClick={() => setLbScope("all")}
                  className={`rounded-md px-2.5 py-1 transition ${
                    lbScope === "all"
                      ? "bg-surface text-ink border border-line"
                      : "text-muted hover:text-ink"
                  }`}
                >
                  All Matches
                </button>
              </div>
              <button
                type="button"
                onClick={() => void refreshLeaderboard(true)}
                disabled={loadingLb}
                className="inline-flex items-center gap-1.5 rounded-lg border border-line bg-surface px-3 py-1.5 text-xs font-medium text-ink transition hover:bg-surface-subtle disabled:opacity-70"
              >
                {justRefreshedLb && !loadingLb ? (
                  <Check className="h-3.5 w-3.5 text-primary" />
                ) : (
                  <RefreshCw
                    className={`h-3.5 w-3.5 text-muted ${loadingLb ? "animate-spin" : ""}`}
                  />
                )}
                <TextMorph>
                  {loadingLb ? "Refreshing..." : justRefreshedLb ? "Updated" : "Refresh"}
                </TextMorph>
              </button>
            </div>
          </div>

          {activeLeaderboard.length === 0 ? (
            <div className="mt-4 flex flex-1 flex-col items-center justify-center rounded-lg border border-dashed border-line bg-surface-subtle px-6 py-10 text-center">
              <Medal className="h-7 w-7 text-muted" aria-hidden="true" />
              <TextEffect
                as="p"
                onceKey="lb-empty-title"
                className="mt-2 text-sm font-semibold text-ink"
              >
                No scored predictions yet
              </TextEffect>
              <p className="mt-1 max-w-xs text-xs text-muted">
                Lock a prediction for an upcoming over — points appear automatically once the over completes.
              </p>
            </div>
          ) : (
            <div className="mt-4 overflow-x-auto">
              <table className="w-full text-left text-sm">
                <thead>
                  <tr className="border-b border-line text-[11px] uppercase tracking-wider text-muted">
                    <th className="py-2 pr-3 font-semibold">Rank</th>
                    <th className="py-2 pr-3 font-semibold">Fan</th>
                    <th className="py-2 pr-3 text-right font-semibold">Scored</th>
                    <th className="py-2 text-right font-semibold">Points</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-line">
                  {activeLeaderboard.map((entry) => {
                    const isMe = Boolean(
                      entry.is_self || (user && entry.user_id && entry.user_id === user.id)
                    );
                    const rankBadge =
                      entry.rank === 1
                        ? "bg-six-tint text-six border-six-line"
                        : "bg-surface-subtle text-ink border-line";

                    return (
                      <tr
                        key={`${lbScope}-${entry.rank}-${entry.user_name}`}
                        className={isMe ? "bg-primary-tint" : ""}
                      >
                        <td className="py-2.5 pr-3">
                          <span
                            className={`inline-flex h-6 w-6 items-center justify-center rounded-full border text-xs font-bold tabular-nums ${rankBadge}`}
                          >
                            {entry.rank}
                          </span>
                        </td>
                        <td className="py-2.5 pr-3 font-medium text-ink">
                          {entry.user_name}
                          {isMe && (
                            <span className="ml-2 rounded border border-primary-line bg-surface px-1.5 py-0.5 text-[10px] font-semibold text-primary">
                              You
                            </span>
                          )}
                        </td>
                        <td className="py-2.5 pr-3 text-right text-xs text-muted tabular-nums">
                          {entry.predictions_scored}
                        </td>
                        <td className="py-2.5 text-right font-bold text-primary tabular-nums">
                          <AnimatedNumber value={entry.points} />
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          )}
        </section>
      </div>

      {/* My Predictions Tracker */}
      {user && (
        <section className="kb-surface rounded-xl p-4 sm:p-5">
          <div className="flex items-center justify-between gap-2">
            <div className="flex items-center gap-2">
              <Flame className="h-4 w-4 text-primary" aria-hidden="true" />
              <h2 className="text-base font-bold text-ink">
                My Predictions
              </h2>
              <span className="rounded-full border border-line bg-surface-subtle px-2 py-0.5 text-[10px] font-semibold text-muted tabular-nums">
                {myPredictions.length}
              </span>
            </div>
            {loadingPreds && (
              <Loader2 className="h-4 w-4 animate-spin text-muted" />
            )}
          </div>

          {myPredictions.length === 0 ? (
            <p className="mt-3 text-xs text-muted">
              You haven&apos;t locked any predictions for this match yet. Pick an upcoming over above to start tracking.
            </p>
          ) : (
            <div className="mt-3.5 grid grid-cols-1 gap-3 md:grid-cols-2">
              {myPredictions.map((pred) => {
                const overBalls = balls
                  .filter(
                    (b) =>
                      b.innings === pred.innings && b.over_num === pred.over_num
                  )
                  .sort((a, b) => a.seq - b.seq);

                const legalInOver = overBalls.filter((b) => b.is_legal).length;
                const runsInOver = overBalls.reduce(
                  (sum, b) => sum + b.runs + b.extras,
                  0
                );
                const actualBucket = bucketForRuns(runsInOver);
                const isLiveOver = !pred.scored && overBalls.length > 0;
                const progressPct = Math.min(
                  100,
                  Math.round((legalInOver / 6) * 100)
                );

                const statusBadge = pred.scored
                  ? (pred.points ?? 0) === 10
                    ? {
                        label: "+10 Exact",
                        cls: "border-primary-line bg-primary-tint text-primary",
                      }
                    : (pred.points ?? 0) === 3
                    ? {
                        label: "+3 Close",
                        cls: "border-six-line bg-six-tint text-six",
                      }
                    : {
                        label: "0 pts",
                        cls: "border-line bg-surface-subtle text-muted",
                      }
                  : isLiveOver
                  ? {
                      label: `Live ${legalInOver}/6`,
                      cls: "border-four-line bg-four-tint text-four",
                    }
                  : {
                      label: "Locked",
                      cls: "border-line bg-surface-subtle text-muted",
                    };

                return (
                  <div
                    key={pred.id ?? `${pred.innings}-${pred.over_num}`}
                    className="kb-surface-subtle rounded-xl p-4 space-y-2.5"
                  >
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <div className="flex items-center gap-2">
                        <span className="text-sm font-bold text-ink tabular-nums">
                          Inn {pred.innings} · Over {pred.over_num}
                        </span>
                        <span className="rounded border border-line bg-surface px-2 py-0.5 text-[11px] font-semibold text-ink tabular-nums">
                          {pred.bucket}
                        </span>
                      </div>
                      <span
                        className={`inline-flex items-center gap-1 rounded-full border px-2.5 py-0.5 text-[10px] font-semibold uppercase tracking-wider tabular-nums ${statusBadge.cls}`}
                      >
                        {!pred.scored && !isLiveOver && (
                          <Clock className="h-3 w-3" />
                        )}
                        {statusBadge.label}
                      </span>
                    </div>

                    <div className="space-y-1">
                      <div className="flex items-center justify-between text-[11px] text-muted tabular-nums">
                        <span>
                          {pred.scored
                            ? `Final: ${runsInOver} runs (${actualBucket})`
                            : isLiveOver
                            ? `So far: ${runsInOver} runs`
                            : `Opens when Over ${pred.over_num} begins`}
                        </span>
                        <span>{legalInOver}/6 balls</span>
                      </div>
                      <div className="h-2 w-full overflow-hidden rounded-full bg-surface border border-line">
                        <div
                          className={`h-full transition-all duration-300 ${
                            pred.scored
                              ? (pred.points ?? 0) === 10
                                ? "bg-primary"
                                : (pred.points ?? 0) === 3
                                ? "bg-six"
                                : "bg-muted"
                              : "bg-four"
                          }`}
                          style={{ width: `${pred.scored ? 100 : progressPct}%` }}
                        />
                      </div>
                    </div>

                    {overBalls.length > 0 && (
                      <div className="flex flex-wrap items-center gap-1.5 pt-0.5">
                        {overBalls.map((b) => {
                          const badge = getBallBadge(b);
                          return (
                            <span
                              key={b.seq}
                              className={`inline-flex h-6 min-w-6 items-center justify-center rounded-full px-1.5 text-[10px] font-bold tabular-nums ${badge.className}`}
                            >
                              {badge.label}
                            </span>
                          );
                        })}
                      </div>
                    )}
                  </div>
                );
              })}
            </div>
          )}
        </section>
      )}
    </div>
  );
}
