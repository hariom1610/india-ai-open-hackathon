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
  gameChanged: boolean;
  gameNo: number | null;
  balls: Ball[];
  lastSeq: number;
  seenSeq: Set<number>;
  scoreboard: Scoreboard | null;
}

/**
 * Pure ball deduplication, game rollover & ordering helper used by useMatchSocket.
 * - Drops duplicate seq <= already seen and stale balls from an earlier game_no.
 * - When game_no advances, clears the feed while keeping seenSeq and lastSeq monotonic.
 */
export function mergeBallIntoFeed(
  currentBalls: Ball[],
  seenSeq: Set<number>,
  currentLastSeq: number,
  currentScoreboard: Scoreboard | null,
  incomingBall: Ball,
  nextScoreboard?: Scoreboard,
  currentGameNo: number | null = null
): BallMergeResult {
  const effectiveGameNo =
    currentGameNo ??
    currentBalls[0]?.game_no ??
    currentScoreboard?.game_no ??
    null;
  const incomingGameNo =
    incomingBall.game_no ?? nextScoreboard?.game_no ?? effectiveGameNo;

  // Ignore stale ball belonging to an earlier game than the current cursor
  if (
    effectiveGameNo !== null &&
    incomingGameNo !== null &&
    incomingGameNo < effectiveGameNo
  ) {
    const nextSeen = new Set(seenSeq);
    nextSeen.add(incomingBall.seq);
    return {
      inserted: false,
      gameChanged: false,
      gameNo: effectiveGameNo,
      balls: currentBalls,
      lastSeq: Math.max(currentLastSeq, incomingBall.seq),
      seenSeq: nextSeen,
      scoreboard: currentScoreboard,
    };
  }

  if (seenSeq.has(incomingBall.seq)) {
    const nextSb =
      nextScoreboard &&
      (effectiveGameNo === null ||
        nextScoreboard.game_no === undefined ||
        nextScoreboard.game_no >= effectiveGameNo)
        ? nextScoreboard
        : currentScoreboard;
    return {
      inserted: false,
      gameChanged: false,
      gameNo: effectiveGameNo,
      balls: currentBalls,
      lastSeq: currentLastSeq,
      seenSeq,
      scoreboard: nextSb,
    };
  }

  const nextSeen = new Set(seenSeq);
  nextSeen.add(incomingBall.seq);
  const nextSeq = Math.max(currentLastSeq, incomingBall.seq);

  // New game on the same match ID ('demo'): clear old game feed, keep seq cursor
  if (
    effectiveGameNo !== null &&
    incomingGameNo !== null &&
    incomingGameNo > effectiveGameNo
  ) {
    return {
      inserted: true,
      gameChanged: true,
      gameNo: incomingGameNo,
      balls: [incomingBall],
      lastSeq: nextSeq,
      seenSeq: nextSeen,
      scoreboard: nextScoreboard ?? null,
    };
  }

  const nextBalls = [incomingBall, ...currentBalls].sort((a, b) => b.seq - a.seq);

  return {
    inserted: true,
    gameChanged: false,
    gameNo: incomingGameNo,
    balls: nextBalls,
    lastSeq: nextSeq,
    seenSeq: nextSeen,
    scoreboard: nextScoreboard ?? currentScoreboard,
  };
}

/**
 * Check whether an incoming game_no is newer than the active game_no.
 */
export function shouldRolloverGame(
  currentGameNo: number | null,
  incomingGameNo?: number | null
): boolean {
  return (
    currentGameNo !== null &&
    typeof incomingGameNo === "number" &&
    incomingGameNo > currentGameNo
  );
}

/**
 * Create an empty initial match cursor.
 */
export function createEmptyMatchCursor(): {
  balls: Ball[];
  seenSeq: Set<number>;
  lastSeq: number;
  gameNo: number | null;
  scoreboard: Scoreboard | null;
} {
  return {
    balls: [],
    seenSeq: new Set<number>(),
    lastSeq: 0,
    gameNo: null,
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

/**
 * Decide how to handle a public WebSocket `leaderboard_update` event.
 * Public WS events omit `user_id` and always set `is_self: false`, so signed-in
 * users refetch the authenticated REST leaderboard to keep their "You" highlight.
 */
export function shouldRefetchLeaderboardOnWsUpdate(
  hasAuthToken: boolean,
  currentGameNo: number | null,
  eventGameNo?: number | null
): "ignore" | "apply" | "refetch" {
  if (
    typeof eventGameNo === "number" &&
    currentGameNo !== null &&
    eventGameNo < currentGameNo
  ) {
    return "ignore";
  }
  return hasAuthToken ? "refetch" : "apply";
}

/**
 * Check whether a leaderboard row belongs to the signed-in user using only
 * the server-computed `is_self` flag (never raw `user_id`).
 */
export function isSelfLeaderboardEntry(
  entry: { is_self?: boolean },
  hasUser: boolean
): boolean {
  return Boolean(hasUser && entry.is_self);
}
