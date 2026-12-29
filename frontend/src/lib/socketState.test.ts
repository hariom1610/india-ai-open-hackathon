import test from "node:test";
import assert from "node:assert/strict";
import {
  buildWsUrl,
  computeReconnectDelayMs,
  createEmptyMatchCursor,
  isLivePostReplayBall,
  isSelfLeaderboardEntry,
  mergeBallIntoFeed,
  shouldRefetchLeaderboardOnWsUpdate,
  shouldRolloverGame,
} from "./socketState.ts";
import {
  getGameNoSync,
  getLastSeqSync,
  readSnapshotSync,
  saveCachedSnapshot,
} from "./offlineCache.ts";
import type { Ball } from "./types.ts";

function makeBall(seq: number, gameNo = 1, runs = 1): Ball {
  return {
    match_id: "demo",
    game_no: gameNo,
    seq,
    innings: 1,
    over_num: Math.floor((seq - 1) / 6),
    ball_in_over: ((seq - 1) % 6) + 1,
    is_legal: true,
    runs,
    extras: 0,
    is_wicket: false,
    batter: "R. Sharma",
    bowler: "M. Starc",
  };
}

test("buildWsUrl includes matchId and since cursor for reconnect catch-up", () => {
  const url = buildWsUrl("demo", 14, "ws://localhost:8080");
  assert.equal(url, "ws://localhost:8080/ws?matchId=demo&since=14");

  const url2 = buildWsUrl("demo", 0, "ws://localhost:8080/ws/");
  assert.equal(url2, "ws://localhost:8080/ws?matchId=demo&since=0");
});

test("computeReconnectDelayMs applies capped exponential backoff with jitter", () => {
  assert.equal(computeReconnectDelayMs(0, 0), 1000);
  assert.equal(computeReconnectDelayMs(1, 0), 2000);
  assert.equal(computeReconnectDelayMs(2, 0.5), 4200);
  assert.equal(computeReconnectDelayMs(10, 0), 15000);
});

test("mergeBallIntoFeed deduplicates replayed balls and keeps descending seq order", () => {
  const cursor = createEmptyMatchCursor();

  const r1 = mergeBallIntoFeed(cursor.balls, cursor.seenSeq, cursor.lastSeq, cursor.scoreboard, makeBall(1));
  assert.equal(r1.inserted, true);
  assert.equal(r1.lastSeq, 1);

  const r3 = mergeBallIntoFeed(r1.balls, r1.seenSeq, r1.lastSeq, r1.scoreboard, makeBall(3));
  assert.equal(r3.inserted, true);
  assert.equal(r3.lastSeq, 3);

  // Replay missing ball 2 -> inserted in order [3, 2, 1]
  const r2 = mergeBallIntoFeed(r3.balls, r3.seenSeq, r3.lastSeq, r3.scoreboard, makeBall(2));
  assert.equal(r2.inserted, true);
  assert.deepEqual(
    r2.balls.map((b) => b.seq),
    [3, 2, 1]
  );

  // Duplicate ball 2 -> ignored
  const dup = mergeBallIntoFeed(r2.balls, r2.seenSeq, r2.lastSeq, r2.scoreboard, makeBall(2));
  assert.equal(dup.inserted, false);
  assert.deepEqual(
    dup.balls.map((b) => b.seq),
    [3, 2, 1]
  );
});

test("game_no rollover clears feed while keeping monotonic seq cursor", () => {
  const cursor = createEmptyMatchCursor();
  const afterGame1 = mergeBallIntoFeed(
    cursor.balls,
    cursor.seenSeq,
    cursor.lastSeq,
    cursor.scoreboard,
    makeBall(42, 1, 2),
    undefined,
    cursor.gameNo
  );
  assert.equal(afterGame1.lastSeq, 42);
  assert.equal(afterGame1.gameNo, 1);
  assert.equal(afterGame1.gameChanged, false);

  // Game 2 starts on the same match ID ('demo') with strictly higher seq=43
  const afterGame2 = mergeBallIntoFeed(
    afterGame1.balls,
    afterGame1.seenSeq,
    afterGame1.lastSeq,
    afterGame1.scoreboard,
    makeBall(43, 2, 4),
    undefined,
    afterGame1.gameNo
  );
  assert.equal(afterGame2.inserted, true);
  assert.equal(afterGame2.gameChanged, true);
  assert.equal(afterGame2.gameNo, 2);
  assert.equal(afterGame2.lastSeq, 43);
  assert.deepEqual(
    afterGame2.balls.map((b) => [b.game_no, b.seq]),
    [[2, 43]]
  );
  assert.equal(afterGame2.balls[0].match_id, "demo");

  // Stale ball from game 1 arriving late must not pollute game 2 feed or roll back cursor
  const stale = mergeBallIntoFeed(
    afterGame2.balls,
    afterGame2.seenSeq,
    afterGame2.lastSeq,
    afterGame2.scoreboard,
    makeBall(41, 1, 6),
    undefined,
    afterGame2.gameNo
  );
  assert.equal(stale.inserted, false);
  assert.equal(stale.gameChanged, false);
  assert.equal(stale.lastSeq, 43);
  assert.deepEqual(
    stale.balls.map((b) => [b.game_no, b.seq]),
    [[2, 43]]
  );

  assert.equal(shouldRolloverGame(1, 2), true);
  assert.equal(shouldRolloverGame(2, 2), false);
  assert.equal(shouldRolloverGame(2, 1), false);
  assert.equal(shouldRolloverGame(null, 2), false);
});

test("offlineCache clears old game balls on game_no change while keeping seq cursor", async () => {
  const storageMap = new Map<string, string>();
  const mockLocalStorage = {
    getItem: (k: string) => storageMap.get(k) ?? null,
    setItem: (k: string, v: string) => {
      storageMap.set(k, String(v));
    },
    removeItem: (k: string) => {
      storageMap.delete(k);
    },
  };
  const prevWindow = (globalThis as { window?: unknown }).window;
  (globalThis as { window?: unknown }).window = { localStorage: mockLocalStorage };

  try {
    await saveCachedSnapshot("demo", 20, null, [makeBall(19, 1), makeBall(20, 1)], 1);
    assert.equal(getLastSeqSync("demo"), 20);
    assert.equal(getGameNoSync("demo"), 1);

    // Game 2 rolls over: old game 1 balls are dropped, lastSeq keeps advancing
    await saveCachedSnapshot("demo", 21, null, [makeBall(20, 1), makeBall(21, 2)], 2);
    assert.equal(getLastSeqSync("demo"), 21);
    assert.equal(getGameNoSync("demo"), 2);

    const snap = readSnapshotSync("demo");
    assert.equal(snap.lastSeq, 21);
    assert.equal(snap.gameNo, 2);
    assert.deepEqual(
      snap.balls.map((b) => [b.game_no, b.seq]),
      [[2, 21]]
    );

    // Attempting to save stale game 1 snapshot never downgrades cursor or gameNo
    await saveCachedSnapshot("demo", 15, null, [makeBall(15, 1)], 1);
    assert.equal(getLastSeqSync("demo"), 21);
    assert.equal(getGameNoSync("demo"), 2);
    assert.deepEqual(readSnapshotSync("demo").balls, []);
  } finally {
    if (prevWindow === undefined) {
      delete (globalThis as { window?: unknown }).window;
    } else {
      (globalThis as { window?: unknown }).window = prevWindow;
    }
  }
});

test("replay_complete gates ball animations and wicket alerts across reconnects", () => {
  // Before replay_complete: even newly inserted balls (higher seq) must NOT animate or alert
  assert.equal(isLivePostReplayBall(false, true), false);
  assert.equal(isLivePostReplayBall(false, false), false);

  // After replay_complete: only newly inserted balls animate and alert
  assert.equal(isLivePostReplayBall(true, true), true);
  assert.equal(isLivePostReplayBall(true, false), false);

  // Simulate reconnect: replayComplete resets to false -> replayed wicket ball is suppressed
  let replayComplete = true;
  assert.equal(isLivePostReplayBall(replayComplete, true), true);
  replayComplete = false; // reconnect
  const replayedWicket = { ...makeBall(15, 1, 0), is_wicket: true };
  const merged = mergeBallIntoFeed([], new Set([14]), 14, null, replayedWicket);
  assert.equal(merged.inserted, true);
  assert.equal(isLivePostReplayBall(replayComplete, merged.inserted), false);

  // Once replay_complete arrives on the new socket, subsequent ball animates & alerts
  replayComplete = true;
  const liveBall = { ...makeBall(16, 1, 4) };
  const mergedLive = mergeBallIntoFeed(merged.balls, merged.seenSeq, merged.lastSeq, null, liveBall);
  assert.equal(isLivePostReplayBall(replayComplete, mergedLive.inserted), true);
});

test("leaderboard_update refetches authenticated REST to preserve You highlight without user_id", () => {
  assert.equal(shouldRefetchLeaderboardOnWsUpdate(true, 2, 1), "ignore");
  assert.equal(shouldRefetchLeaderboardOnWsUpdate(false, 2, 1), "ignore");
  assert.equal(shouldRefetchLeaderboardOnWsUpdate(false, 2, 2), "apply");
  assert.equal(shouldRefetchLeaderboardOnWsUpdate(false, null, 1), "apply");
  assert.equal(shouldRefetchLeaderboardOnWsUpdate(true, 2, 2), "refetch");
  assert.equal(shouldRefetchLeaderboardOnWsUpdate(true, 2, 3), "refetch");
  assert.equal(shouldRefetchLeaderboardOnWsUpdate(true, null, undefined), "refetch");

  assert.equal(isSelfLeaderboardEntry({ is_self: true }, true), true);
  assert.equal(isSelfLeaderboardEntry({ is_self: true }, false), false);
  assert.equal(isSelfLeaderboardEntry({ is_self: false }, true), false);
  assert.equal(isSelfLeaderboardEntry({}, true), false);
});
