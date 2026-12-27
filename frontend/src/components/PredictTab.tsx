"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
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
import { TiltCard } from "./TiltCard";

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
  { value: "11+", label: "11+ Runs", hint: "Big over!" },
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
  const innBalls = useMemo(
    () => balls.filter((b) => b.innings === currentInnings),
    [balls, currentInnings]
  );

  // Backend uses 0-indexed over_num: Over 0 = balls 0.1-0.6, Over 1 = balls 1.1-1.6
  const maxOverStarted = useMemo(() => {
    if (innBalls.length === 0) return -1;
    return Math.max(...innBalls.map((b) => b.over_num));
  }, [innBalls]);

  const minPredictableOver = Math.min(19, Math.max(0, maxOverStarted + 1));

  const [innings, setInnings] = useState<InningsNumber>(currentInnings);
  const [overNum, setOverNum] = useState<number>(minPredictableOver);
  const [bucket, setBucket] = useState<PredictionBucket>("6-10");
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<{ status?: number; message: string } | null>(null);
  const [success, setSuccess] = useState<string | null>(null);

  const [myPredictions, setMyPredictions] = useState<PredictionRecord[]>([]);
  const [loadingPreds, setLoadingPreds] = useState(false);

  const [loadingLb, setLoadingLb] = useState(false);
  const [justRefreshedLb, setJustRefreshedLb] = useState(false);
  const lbTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);

  // Only bump overNum forward if it becomes locked by live play or innings changes
  useEffect(() => {
    setInnings(currentInnings);
  }, [currentInnings]);

  useEffect(() => {
    if (innings === currentInnings && overNum < minPredictableOver) {
      setOverNum(minPredictableOver);
    }
  }, [innings, currentInnings, minPredictableOver, overNum]);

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

  // Auto-sync user predictions whenever the live leaderboard updates (an over just completed!)
  useEffect(() => {
    if (user && leaderboard.length > 0) {
      void fetchMyPredictions();
    }
  }, [leaderboard, user, fetchMyPredictions]);

  // Also refresh predictions whenever a legal over finishes in the balls feed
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
    };
  }, []);

  const refreshLeaderboard = async (isManual = false) => {
    const start = Date.now();
    setLoadingLb(true);
    setJustRefreshedLb(false);
    try {
      const [lbRes] = await Promise.all([
        api.getLeaderboard(matchId),
        fetchMyPredictions(),
      ]);
      onLeaderboardRefresh(lbRes.leaderboard);
      if (isManual) {
        const wait = Math.max(0, 500 - (Date.now() - start));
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
      // Advance picker to the next open over automatically
      setOverNum((prev) => Math.min(19, prev + 1));
    } catch (err) {
      if (err instanceof ApiError) {
        if (err.status === 401) onRequireAuth();
        setError({
          status: err.status,
          message:
            err.status === 409
              ? err.message
              : err.message || "Could not submit prediction.",
        });
      } else {
        setError({ message: "Network error while submitting prediction." });
      }
    } finally {
      setSubmitting(false);
    }
  };

  const myRank = user
    ? leaderboard.find((e) => e.user_id === user.id) ?? null
    : null;

  const quickOvers = [
    { label: "Next", over: minPredictableOver },
    { label: "+1", over: Math.min(19, minPredictableOver + 1) },
    { label: "+2", over: Math.min(19, minPredictableOver + 2) },
  ].filter(
    (item, idx, arr) => arr.findIndex((x) => x.over === item.over) === idx
  );

  return (
    <div className="space-y-4 animate-fade-up-3d">
      <div className="grid grid-cols-1 gap-4 lg:grid-cols-12">
        {/* Prediction Card */}
        <section className="glass-panel lg:col-span-5 rounded-3xl p-4 sm:p-5">
          <div className="flex items-center justify-between gap-2">
            <div>
              <h2 className="flex items-center gap-2 text-base font-bold text-white">
                <Target className="h-4 w-4 accent-text" aria-hidden="true" />
                Predict the Over
              </h2>
              <p className="text-xs text-slate-400">
                Exact = <strong className="text-emerald-300">+10 pts</strong> • Adjacent ={" "}
                <strong className="text-amber-300">+3 pts</strong>
              </p>
            </div>
            <span className="accent-badge rounded-full px-2.5 py-0.5 text-[10px] font-bold uppercase tracking-wider">
              {scoreboard ? `Live ${scoreboard.overs} ov` : "Live Game"}
            </span>
          </div>

          <form onSubmit={handleSubmit} className="mt-4 space-y-4">
            <div className="grid grid-cols-2 gap-3">
              <div>
                <label
                  htmlFor="pred-innings"
                  className="mb-1 block text-xs font-medium text-slate-300"
                >
                  Innings
                </label>
                <select
                  id="pred-innings"
                  value={innings}
                  onChange={(e) =>
                    setInnings(Number(e.target.value) as InningsNumber)
                  }
                  className="w-full rounded-xl border border-white/15 bg-black/35 px-3 py-2 text-sm text-white focus:border-white/40 focus:outline-none focus:ring-2 focus:ring-white/20"
                >
                  <option value={1}>Innings 1</option>
                  <option value={2}>Innings 2</option>
                </select>
              </div>
              <div>
                <label
                  htmlFor="pred-over"
                  className="mb-1 block text-xs font-medium text-slate-300"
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
                  className="w-full rounded-xl border border-white/15 bg-black/35 px-3 py-2 text-sm text-white tabular-nums focus:border-white/40 focus:outline-none focus:ring-2 focus:ring-white/20"
                />
              </div>
            </div>

            {/* Quick Over Chips + Exact Ball Range Hint */}
            <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-white/10 bg-white/[0.04] px-3 py-2 text-[11px]">
              <span className="text-slate-300 tabular-nums">
                Targeting{" "}
                <strong className="text-white">
                  balls {overNum}.1 – {overNum}.6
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
                    className={`rounded-md px-2 py-0.5 font-semibold tabular-nums transition ${
                      overNum === item.over && innings === currentInnings
                        ? "bg-white/20 text-white"
                        : "bg-white/5 text-slate-400 hover:text-white"
                    }`}
                  >
                    {item.label} ({item.over})
                  </button>
                ))}
              </div>
            </div>

            <div>
              <span className="mb-1.5 block text-xs font-medium text-slate-300">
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
                      className={`rounded-xl border p-2.5 text-center transition-all duration-150 focus:outline-none focus:ring-2 focus:ring-white/30 ${
                        selected
                          ? "accent-badge scale-[1.03] shadow-lg"
                          : "border-white/12 bg-black/30 text-slate-300 hover:border-white/25 hover:text-white"
                      }`}
                    >
                      <div className="text-xs font-bold tabular-nums">
                        {item.label}
                      </div>
                      <div className="mt-0.5 text-[10px] opacity-75">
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
                className="animate-fade-up-3d flex items-start gap-2 rounded-xl border border-rose-400/40 bg-rose-500/14 px-3 py-2.5 text-xs text-rose-100"
              >
                <AlertCircle className="h-4 w-4 shrink-0 text-rose-300 mt-0.5" />
                <span>
                  {error.status === 409 && (
                    <strong className="mr-1 text-rose-200">[Locked]</strong>
                  )}
                  {error.message}
                </span>
              </div>
            )}

            {success && (
              <div
                role="status"
                className="animate-fade-up-3d flex items-start gap-2 rounded-xl border border-emerald-400/40 bg-emerald-500/14 px-3 py-2.5 text-xs text-emerald-100"
              >
                <CheckCircle2 className="h-4 w-4 shrink-0 text-emerald-300 mt-0.5" />
                <span>{success}</span>
              </div>
            )}

            {user ? (
              <button
                type="submit"
                disabled={submitting}
                className="accent-btn inline-flex w-full items-center justify-center gap-2 rounded-xl px-4 py-2.5 text-sm font-bold disabled:opacity-60 focus:outline-none focus:ring-2 focus:ring-white/40"
              >
                {submitting && <Loader2 className="h-4 w-4 animate-spin" />}
                Lock Prediction for Over {overNum}
              </button>
            ) : (
              <button
                type="button"
                onClick={onRequireAuth}
                className="accent-badge inline-flex w-full items-center justify-center gap-2 rounded-xl py-2.5 text-sm font-semibold transition hover:brightness-110"
              >
                <Lock className="h-4 w-4" />
                Sign in to Predict
              </button>
            )}
          </form>
        </section>

        {/* Leaderboard */}
        <section className="glass-panel lg:col-span-7 rounded-3xl p-4 sm:p-5 flex flex-col">
          <div className="flex items-center justify-between gap-2">
            <div className="flex items-center gap-2">
              <Trophy className="h-4 w-4 text-amber-400" aria-hidden="true" />
              <h2 className="text-base font-bold text-white">Live Leaderboard</h2>
              {myRank && (
                <span className="accent-badge rounded-full px-2 py-0.5 text-[10px] font-bold tabular-nums">
                  Your Rank #{myRank.rank} • {myRank.points} pts
                </span>
              )}
            </div>
            <button
              type="button"
              onClick={() => void refreshLeaderboard(true)}
              disabled={loadingLb}
              className={`inline-flex items-center gap-1.5 rounded-xl border px-3 py-1.5 text-xs font-semibold transition-all duration-200 active:scale-95 disabled:opacity-75 ${
                loadingLb
                  ? "border-amber-400/45 bg-amber-500/18 text-amber-100"
                  : justRefreshedLb
                  ? "border-emerald-400/45 bg-emerald-500/18 text-emerald-100"
                  : "border-white/15 bg-white/8 text-slate-200 hover:border-white/30 hover:text-white"
              }`}
            >
              {justRefreshedLb && !loadingLb ? (
                <Check className="h-3.5 w-3.5 text-emerald-300" />
              ) : (
                <RefreshCw
                  className={`h-3.5 w-3.5 ${loadingLb ? "animate-spin-fast text-amber-300" : ""}`}
                />
              )}
              {loadingLb ? "Refreshing..." : justRefreshedLb ? "Updated" : "Refresh"}
            </button>
          </div>

          {leaderboard.length === 0 ? (
            <div className="mt-4 flex flex-1 flex-col items-center justify-center rounded-2xl border border-dashed border-white/15 bg-black/20 px-6 py-10 text-center">
              <Medal className="h-8 w-8 text-slate-500" aria-hidden="true" />
              <p className="mt-2 text-sm font-semibold text-slate-200">
                No scored predictions yet
              </p>
              <p className="mt-1 max-w-xs text-xs text-slate-400">
                Lock a prediction for an upcoming over — points appear automatically once all 6 legal balls of that over finish.
              </p>
            </div>
          ) : (
            <div className="mt-4 overflow-x-auto">
              <table className="w-full text-left text-sm">
                <thead>
                  <tr className="border-b border-white/10 text-[11px] uppercase tracking-wider text-slate-400">
                    <th className="py-2 pr-3 font-semibold">Rank</th>
                    <th className="py-2 pr-3 font-semibold">Fan</th>
                    <th className="py-2 pr-3 text-right font-semibold">Scored</th>
                    <th className="py-2 text-right font-semibold">Points</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-white/8">
                  {leaderboard.map((entry) => {
                    const isMe = user && entry.user_id === user.id;
                    const rankBadge =
                      entry.rank === 1
                        ? "bg-amber-500/25 text-amber-200 border-amber-400/50"
                        : entry.rank === 2
                        ? "bg-slate-400/20 text-slate-100 border-slate-300/40"
                        : entry.rank === 3
                        ? "bg-orange-500/20 text-orange-200 border-orange-400/40"
                        : "bg-white/8 text-slate-300 border-white/15";

                    return (
                      <tr
                        key={entry.user_id}
                        className={isMe ? "bg-white/[0.07]" : ""}
                      >
                        <td className="py-2.5 pr-3">
                          <span
                            className={`inline-flex h-6 w-6 items-center justify-center rounded-full border text-xs font-bold tabular-nums ${rankBadge}`}
                          >
                            {entry.rank}
                          </span>
                        </td>
                        <td className="py-2.5 pr-3 font-medium text-white">
                          {entry.user_name}
                          {isMe && (
                            <span className="ml-2 accent-badge rounded px-1.5 py-0.5 text-[10px] font-bold">
                              You
                            </span>
                          )}
                        </td>
                        <td className="py-2.5 pr-3 text-right text-xs text-slate-400 tabular-nums">
                          {entry.predictions_scored}
                        </td>
                        <td className="py-2.5 text-right font-black accent-text tabular-nums">
                          {entry.points}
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

      {/* Live My Predictions Tracker */}
      {user && (
        <section className="glass-panel rounded-3xl p-4 sm:p-5">
          <div className="flex items-center justify-between gap-2">
            <div className="flex items-center gap-2">
              <Flame className="h-4 w-4 accent-text" aria-hidden="true" />
              <h2 className="text-base font-bold text-white">
                My Predictions Tracker
              </h2>
              <span className="rounded-full border border-white/15 bg-white/8 px-2 py-0.5 text-[10px] font-bold text-slate-300 tabular-nums">
                {myPredictions.length}
              </span>
            </div>
            {loadingPreds && (
              <Loader2 className="h-4 w-4 animate-spin text-slate-400" />
            )}
          </div>

          {myPredictions.length === 0 ? (
            <p className="mt-3 text-xs text-slate-400">
              You haven&apos;t locked any predictions for this match yet. Pick an upcoming over above and watch it track ball-by-ball right here!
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
                        label: "+10 PTS EXACT!",
                        cls: "border-emerald-400/50 bg-emerald-500/20 text-emerald-200",
                      }
                    : (pred.points ?? 0) === 3
                    ? {
                        label: "+3 PTS CLOSE",
                        cls: "border-amber-400/50 bg-amber-500/20 text-amber-200",
                      }
                    : {
                        label: "0 PTS",
                        cls: "border-white/15 bg-white/8 text-slate-300",
                      }
                  : isLiveOver
                  ? {
                      label: `LIVE ${legalInOver}/6`,
                      cls: "border-sky-400/50 bg-sky-500/20 text-sky-200 animate-pulse",
                    }
                  : {
                      label: "WAITING",
                      cls: "border-white/15 bg-white/6 text-slate-300",
                    };

                return (
                  <TiltCard
                    key={pred.id ?? `${pred.innings}-${pred.over_num}`}
                    maxTilt={4}
                  >
                    <div
                      className={`glass-subcard rounded-2xl p-4 space-y-2.5 h-full ${
                        pred.scored && (pred.points ?? 0) === 10
                          ? "!border-emerald-400/45 shadow-[0_0_24px_-8px_rgba(16,185,129,0.35)]"
                          : ""
                      }`}
                    >
                      <div className="flex items-center justify-between gap-2">
                        <div className="flex items-center gap-2">
                          <span className="text-sm font-black text-white tabular-nums">
                            Inn {pred.innings} • Over {pred.over_num}
                          </span>
                          <span className="rounded-md bg-white/10 px-2 py-0.5 text-[11px] font-semibold text-slate-200 tabular-nums">
                            Pick: {pred.bucket}
                          </span>
                        </div>
                        <span
                          className={`inline-flex items-center gap-1 rounded-full border px-2.5 py-0.5 text-[10px] font-extrabold uppercase tracking-wider tabular-nums ${statusBadge.cls}`}
                        >
                          {!pred.scored && !isLiveOver && (
                            <Clock className="h-3 w-3" />
                          )}
                          {statusBadge.label}
                        </span>
                      </div>

                      {/* Live / Final Progress Bar */}
                      <div className="space-y-1">
                        <div className="flex items-center justify-between text-[11px] text-slate-400 tabular-nums">
                          <span>
                            {pred.scored
                              ? `Final over total: ${runsInOver} runs (${actualBucket})`
                              : isLiveOver
                              ? `Current over total: ${runsInOver} runs so far`
                              : `Starts after over ${Math.max(0, pred.over_num - 1)} finishes`}
                          </span>
                          <span>{legalInOver}/6 balls</span>
                        </div>
                        <div className="h-2 w-full overflow-hidden rounded-full bg-white/8 ring-1 ring-inset ring-white/10">
                          <div
                            className={`h-full rounded-full transition-all duration-500 ${
                              pred.scored
                                ? (pred.points ?? 0) === 10
                                  ? "bg-gradient-to-r from-emerald-400 to-teal-300"
                                  : (pred.points ?? 0) === 3
                                  ? "bg-gradient-to-r from-amber-400 to-yellow-300"
                                  : "bg-slate-500"
                                : "bg-gradient-to-r from-sky-400 to-cyan-300"
                            }`}
                            style={{ width: `${pred.scored ? 100 : progressPct}%` }}
                          />
                        </div>
                      </div>

                      {/* Mini ball chips for that over */}
                      {overBalls.length > 0 && (
                        <div className="flex flex-wrap items-center gap-1.5 pt-0.5">
                          {overBalls.map((b) => {
                            const badge = getBallBadge(b);
                            return (
                              <span
                                key={b.seq}
                                className={`animate-ball-pop inline-flex h-6 min-w-6 items-center justify-center rounded-full px-1.5 text-[10px] font-extrabold tabular-nums ${badge.className}`}
                              >
                                {badge.label}
                              </span>
                            );
                          })}
                        </div>
                      )}
                    </div>
                  </TiltCard>
                );
              })}
            </div>
          )}
        </section>
      )}
    </div>
  );
}
