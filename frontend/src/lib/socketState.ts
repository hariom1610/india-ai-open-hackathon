import type { Ball, Scoreboard } from "./types";

export function buildWsUrl(matchId: string, since: number, baseUrl?: string): string {
  const rawBase = (
    baseUrl ??
    (typeof process !== "undefined" ? process.env.NEXT_PUBLIC_WS_URL : undefined) ??
    "ws://localhost:8000/ws"
  ).replace(/\/+$/, "");
  const wsEndpoint = rawBase.endsWith("/ws") ? rawBase : `${rawBase}/ws`;
  const params = new URLSearchParams({
    matchId,
    since: String(Math.max(0, Math.floor(since))),
  });
  return `${wsEndpoint}?${params.toString()}`;
}

export function computeReconnectDelayMs(
  retryAttempt: number,
  jitterValue = Math.random()
): number {
  const safeAttempt = Math.max(0, retryAttempt);
  const baseDelay = Math.min(15000, 1000 * Math.pow(2, safeAttempt));
  const jitter = Math.floor(Math.max(0, Math.min(1, jitterValue)) * 400);
  return baseDelay + jitter;
}

export interface BallMergeResult {
  inserted: boolean;
  balls: Ball[];
  lastSeq: number;
  seenSeq: Set<number>;
  scoreboard: Scoreboard | null;
}

/**
 * Pure ball deduplication & ordering helper used directly by useMatchSocket.
 * Drops duplicate seq <= already seen while keeping scoreboard up to date.
 */
export function mergeBallIntoFeed(
  currentBalls: Ball[],
  seenSeq: Set<number>,
  currentLastSeq: number,
  currentScoreboard: Scoreboard | null,
  incomingBall: Ball,
  nextScoreboard?: Scoreboard
): BallMergeResult {
  if (seenSeq.has(incomingBall.seq)) {
    return {
      inserted: false,
      balls: currentBalls,
      lastSeq: currentLastSeq,
      seenSeq,
      scoreboard: nextScoreboard ?? currentScoreboard,
    };
  }

  const nextSeen = new Set(seenSeq);
  nextSeen.add(incomingBall.seq);
  const nextBalls = [incomingBall, ...currentBalls].sort((a, b) => b.seq - a.seq);
  const nextSeq = Math.max(currentLastSeq, incomingBall.seq);

  return {
    inserted: true,
    balls: nextBalls,
    lastSeq: nextSeq,
    seenSeq: nextSeen,
    scoreboard: nextScoreboard ?? currentScoreboard,
  };
}

/**
 * Reset cursor state cleanly when switching to a new match ID on restart.
 */
export function createEmptyMatchCursor(): {
  balls: Ball[];
  seenSeq: Set<number>;
  lastSeq: number;
  scoreboard: Scoreboard | null;
} {
  return {
    balls: [],
    seenSeq: new Set<number>(),
    lastSeq: 0,
    scoreboard: null,
  };
}

/**
 * Determine whether an incoming ball event should animate in the UI and
 * trigger live alerts (e.g. Wicket toast/notification).
 * Balls received before `replay_complete` on any connection are replayed
 * and must NEVER animate or fire wicket alerts.
 */
export function isLivePostReplayBall(
  replayComplete: boolean,
  inserted: boolean
): boolean {
  return replayComplete && inserted;
}
