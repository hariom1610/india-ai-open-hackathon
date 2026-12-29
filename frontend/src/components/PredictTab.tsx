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
import { AnimatedBackground } from "@/components/motion-primitives/animated-background";
import { SlidingNumber } from "@/components/motion-primitives/sliding-number";
import { TextMorph } from "@/components/motion-primitives/text-morph";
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
import { OnceTextEffect } from "./OnceTextEffect";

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
  { value: "0-5", label: "0–5 runs", hint: "Tight over" },
  { value: "6-10", label: "6–10 runs", hint: "Steady pace" },
  { value: "11+", label: "11+ runs", hint: "Big over" },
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

  const gameNo = scoreboard?.game_no;
  const prevGameNoRef = useRef<number | undefined>(gameNo);
  useEffect(() => {
    if (
      gameNo !== undefined &&
      prevGameNoRef.current !== undefined &&
      gameNo !== prevGameNoRef.current
    ) {
      setInnings(serverOpenInnings);
      setOverNum(serverOpenOver);
      setError(null);
      setSuccess(null);
      void fetchMyPredictions();
    }
    prevGameNoRef.current = gameNo;
  }, [gameNo, serverOpenInnings, serverOpenOver, fetchMyPredictions]);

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
        `Locked ${bucket} runs for Innings ${innings}, Over ${overNum} (balls ${overNum}.1–${overNum}.6)`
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
          message: err.message || "Could not submit prediction",
        });
      } else {
        setError({ message: "Network error while submitting prediction" });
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
    <div className="space-y-5">
      <div className="grid grid-cols-1 gap-5 lg:grid-cols-12">
        {/* Prediction Card */}
        <section className="kb-surface rounded-2xl p-5 lg:col-span-5">
          <div className="flex items-center justify-between gap-2">
            <div>
              <h2 className="flex items-center gap-2 text-base font-semibold text-ink">
                <Target className="h-4 w-4 text-primary" strokeWidth={1.5} aria-hidden="true" />
                Predict the over
              </h2>
              <p className="mt-0.5 text-xs text-muted">
                Exact <strong className="font-medium text-primary">+10 pts</strong> · Adjacent{" "}
                <strong className="font-medium text-six">+3 pts</strong>
              </p>
            </div>
            <span className="rounded-md border border-primary-line bg-primary-tint px-2 py-0.5 text-[11px] font-medium text-primary tabular-nums">
              {scoreboard ? `${scoreboard.overs} ov` : "Live"}
            </span>
          </div>

          <div
            role="status"
            className={`mt-3.5 rounded-xl border px-3.5 py-2.5 text-xs ${
              predictionsOpen
                ? "border-primary-line bg-primary-tint text-primary"
                : "border-line bg-surface-subtle text-muted"
            }`}
          >
            {predictionsOpen ? (
              <span>
                Open now:{" "}
                <strong className="font-semibold tabular-nums">
                  Inn {serverOpenInnings} · Over {serverOpenOver}
                </strong>{" "}
                — locks at the first delivery of Over {serverOpenOver}.
              </span>
            ) : (
              <span>Predictions are closed for this match.</span>
            )}
          </div>

          <form onSubmit={handleSubmit} className="mt-4 space-y-4">
            <div className="grid grid-cols-2 gap-3">
              <div>
                <label
                  htmlFor="pred-innings"
                  className="mb-1.5 block text-xs font-medium text-ink"
                >
                  Innings
                </label>
                <select
                  id="pred-innings"
                  value={innings}
                  onChange={(e) =>
                    setInnings(Number(e.target.value) as InningsNumber)
                  }
                  className="w-full rounded-xl border border-line bg-surface px-3 py-2 text-sm text-ink focus:border-primary"
                >
                  <option value={1}>Innings 1</option>
                  <option value={2}>Innings 2</option>
                </select>
              </div>
              <div>
                <label
                  htmlFor="pred-over"
                  className="mb-1.5 block text-xs font-medium text-ink"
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
                  className="w-full rounded-xl border border-line bg-surface px-3 py-2 text-sm text-ink tabular-nums focus:border-primary"
                />
              </div>
            </div>

            <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-line bg-surface-subtle px-3 py-2 text-xs">
              <span className="text-muted tabular-nums">
                Over balls:{" "}
                <strong className="font-medium text-ink">
                  {overNum}.1 – {overNum}.6
                </strong>
              </span>
              <div className="flex items-center gap-1.5">
                {quickOvers.map((item) => (
                  <button
                    key={item.over}
                    type="button"
                    onClick={() => {
                      setInnings(currentInnings);
                      setOverNum(item.over);
                    }}
                    className={`rounded-md border px-2 py-0.5 text-[11px] font-medium tabular-nums transition-colors duration-150 ${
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
                Runs bucket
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
                      className={`rounded-xl border p-2.5 text-center transition-colors duration-150 ${
                        selected
                          ? "border-primary bg-primary-tint text-primary"
                          : "border-line bg-surface text-muted hover:bg-surface-subtle hover:text-ink"
                      }`}
                    >
                      <div className="text-xs font-semibold tabular-nums">
                        {item.label}
                      </div>
                      <div className="mt-0.5 text-[11px] opacity-80">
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
                className="flex items-start gap-2 rounded-xl border border-wicket-line bg-wicket-tint px-3 py-2.5 text-xs text-wicket"
              >
                <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" strokeWidth={1.5} aria-hidden="true" />
                <span>
                  {error.status === 409 && (
                    <strong className="mr-1 font-semibold">Locked:</strong>
                  )}
                  {error.message}
                </span>
              </div>
            )}

            {success && (
              <div
                role="status"
                className="flex items-start gap-2 rounded-xl border border-primary-line bg-primary-tint px-3 py-2.5 text-xs text-primary"
              >
                <CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0" strokeWidth={1.5} aria-hidden="true" />
                <span>{success}</span>
              </div>
            )}

            {user ? (
              <button
                type="submit"
                disabled={submitting || !predictionsOpen}
                className="kb-btn-primary inline-flex h-10 w-full items-center justify-center gap-2 rounded-xl px-4 text-sm font-medium disabled:opacity-60"
              >
                {submitting && <Loader2 className="h-4 w-4 animate-spin" />}
                {justLocked && !submitting && <Check className="h-4 w-4" />}
                <TextMorph>
                  {!predictionsOpen
                    ? "Predictions closed"
                    : submitting
                    ? "Locking"
                    : justLocked
                    ? "Locked"
                    : "Lock prediction"}
                </TextMorph>
              </button>
            ) : (
              <button
                type="button"
                onClick={onRequireAuth}
                className="inline-flex h-10 w-full items-center justify-center gap-2 rounded-xl border border-primary-line bg-primary-tint text-sm font-medium text-primary transition-colors duration-150 hover:bg-surface-subtle"
              >
                <Lock className="h-4 w-4" strokeWidth={1.5} aria-hidden="true" />
                Sign in to predict
              </button>
            )}
          </form>
        </section>

        {/* Leaderboard */}
        <section className="kb-surface flex flex-col rounded-2xl p-5 lg:col-span-7">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex flex-wrap items-center gap-2">
              <Trophy className="h-4 w-4 text-six" strokeWidth={1.5} aria-hidden="true" />
              <h2 className="text-base font-semibold text-ink">Leaderboard</h2>
              {myRank && (
                <span className="inline-flex items-center gap-1 rounded-md border border-primary-line bg-primary-tint px-2 py-0.5 text-[11px] font-medium text-primary tabular-nums">
                  Rank #{myRank.rank} · <SlidingNumber value={myRank.points} /> pts
                </span>
              )}
            </div>
            <div className="flex items-center gap-2">
              <div className="inline-flex rounded-xl border border-line bg-surface-subtle p-0.5 text-xs font-medium">
                <AnimatedBackground
                  defaultValue={lbScope}
                  onValueChange={(id) => {
                    if (id === "match" || id === "all") setLbScope(id);
                  }}
                  className="rounded-lg border border-line bg-surface"
                  transition={{ duration: 0.18, ease: [0.22, 1, 0.36, 1] }}
                >
                  <button
                    type="button"
                    data-id="match"
                    className={`rounded-lg px-2.5 py-1 transition-colors duration-150 ${
                      lbScope === "match" ? "text-ink" : "text-muted hover:text-ink"
                    }`}
                  >
                    This match
                  </button>
                  <button
                    type="button"
                    data-id="all"
                    className={`rounded-lg px-2.5 py-1 transition-colors duration-150 ${
                      lbScope === "all" ? "text-ink" : "text-muted hover:text-ink"
                    }`}
                  >
                    All matches
                  </button>
                </AnimatedBackground>
              </div>
              <button
                type="button"
                onClick={() => void refreshLeaderboard(true)}
                disabled={loadingLb}
                className="inline-flex h-8 items-center gap-1.5 rounded-lg border border-line bg-surface px-3 text-xs font-medium text-ink transition-colors duration-150 hover:bg-surface-subtle disabled:opacity-70"
              >
                {justRefreshedLb && !loadingLb ? (
                  <Check className="h-3.5 w-3.5 text-primary" />
                ) : (
                  <RefreshCw
                    className={`h-3.5 w-3.5 text-muted ${loadingLb ? "animate-spin" : ""}`}
                  />
                )}
                <TextMorph>
                  {loadingLb ? "Refreshing" : justRefreshedLb ? "Updated" : "Refresh"}
                </TextMorph>
              </button>
            </div>
          </div>

          {activeLeaderboard.length === 0 ? (
            <div className="mt-4 flex flex-1 flex-col items-center justify-center rounded-xl border border-dashed border-line bg-surface-subtle px-6 py-12 text-center">
              <Medal className="h-6 w-6 text-muted" strokeWidth={1.5} aria-hidden="true" />
              <OnceTextEffect
                as="p"
                onceKey="lb-empty-title"
                className="mt-2.5 text-sm font-semibold text-ink"
              >
                No scored predictions yet
              </OnceTextEffect>
              <p className="mt-1 max-w-xs text-xs text-muted">
                Lock a prediction for an upcoming over. Points appear once the over finishes.
              </p>
            </div>
          ) : (
            <div className="mt-4 overflow-x-auto">
              <table className="w-full text-left text-sm">
                <thead>
                  <tr className="border-b border-line text-xs text-muted">
                    <th className="py-2.5 pr-3 font-medium">Rank</th>
                    <th className="py-2.5 pr-3 font-medium">Fan</th>
                    <th className="py-2.5 pr-3 text-right font-medium">Scored</th>
                    <th className="py-2.5 text-right font-medium">Points</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-line">
                  {activeLeaderboard.map((entry) => {
                    const isMe = Boolean(
                      entry.is_self || (user && entry.user_id && entry.user_id === user.id)
                    );
                    const rankBadge =
                      entry.rank === 1
                        ? "border-six-line bg-six-tint text-six"
                        : "border-line bg-surface-subtle text-ink";

                    return (
                      <tr
                        key={`${lbScope}-${entry.rank}-${entry.user_name}`}
                        className={isMe ? "bg-primary-tint" : ""}
                      >
                        <td className="py-2.5 pr-3">
                          <span
                            className={`inline-flex h-6 w-6 items-center justify-center rounded-md border text-xs font-semibold tabular-nums ${rankBadge}`}
                          >
                            {entry.rank}
                          </span>
                        </td>
                        <td className="py-2.5 pr-3 font-medium text-ink">
                          {entry.user_name}
                          {isMe && (
                            <span className="ml-2 rounded-md border border-primary-line bg-surface px-1.5 py-0.5 text-[11px] font-medium text-primary">
                              You
                            </span>
                          )}
                        </td>
                        <td className="py-2.5 pr-3 text-right text-xs text-muted tabular-nums">
                          {entry.predictions_scored}
                        </td>
                        <td className="py-2.5 text-right font-semibold text-primary tabular-nums">
                          <SlidingNumber value={entry.points} />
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
        <section className="kb-surface rounded-2xl p-5">
          <div className="flex items-center justify-between gap-2">
            <div className="flex items-center gap-2">
              <Flame className="h-4 w-4 text-primary" strokeWidth={1.5} aria-hidden="true" />
              <h2 className="text-base font-semibold text-ink">My predictions</h2>
              <span className="rounded-md border border-line bg-surface-subtle px-2 py-0.5 text-[11px] font-medium text-muted tabular-nums">
                {myPredictions.length}
              </span>
            </div>
            {loadingPreds && (
              <Loader2 className="h-4 w-4 animate-spin text-muted" />
            )}
          </div>

          {myPredictions.length === 0 ? (
            <p className="mt-3 text-xs text-muted">
              No predictions locked for this match yet. Pick an upcoming over above to start tracking.
            </p>
          ) : (
            <div className="mt-4 grid grid-cols-1 gap-3 md:grid-cols-2 xl:grid-cols-3">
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
                const progressRatio = pred.scored
                  ? 1
                  : Math.min(1, legalInOver / 6);

                const statusBadge = pred.scored
                  ? (pred.points ?? 0) === 10
                    ? {
                        label: "+10 exact",
                        cls: "border-primary-line bg-primary-tint text-primary",
                      }
                    : (pred.points ?? 0) === 3
                    ? {
                        label: "+3 close",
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
                    className="kb-surface-subtle space-y-2.5 rounded-xl p-4"
                  >
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <div className="flex items-center gap-2">
                        <span className="text-sm font-semibold text-ink tabular-nums">
                          Inn {pred.innings} · Over {pred.over_num}
                        </span>
                        <span className="rounded-md border border-line bg-surface px-2 py-0.5 text-[11px] font-medium text-ink tabular-nums">
                          {pred.bucket}
                        </span>
                      </div>
                      <span
                        className={`inline-flex items-center gap-1 rounded-md border px-2 py-0.5 text-[11px] font-medium tabular-nums ${statusBadge.cls}`}
                      >
                        {!pred.scored && !isLiveOver && (
                          <Clock className="h-3 w-3" strokeWidth={1.5} />
                        )}
                        {statusBadge.label}
                      </span>
                    </div>

                    <div className="space-y-1.5">
                      <div className="flex items-center justify-between text-xs text-muted tabular-nums">
                        <span>
                          {pred.scored
                            ? `Final: ${runsInOver} runs (${actualBucket})`
                            : isLiveOver
                            ? `So far: ${runsInOver} runs`
                            : `Opens when Over ${pred.over_num} begins`}
                        </span>
                        <span>{legalInOver}/6 balls</span>
                      </div>
                      <div className="h-2 w-full overflow-hidden rounded-full border border-line bg-surface">
                        <div
                          className={`kb-progress-fill h-full w-full ${
                            pred.scored
                              ? (pred.points ?? 0) === 10
                                ? "bg-primary"
                                : (pred.points ?? 0) === 3
                                ? "bg-six"
                                : "bg-muted"
                              : "bg-four"
                          }`}
                          style={{ transform: `scaleX(${progressRatio})` }}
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
                              className={`inline-flex h-6 min-w-6 items-center justify-center rounded-full px-1.5 text-[11px] font-semibold tabular-nums ${badge.className}`}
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
