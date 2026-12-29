import test from "node:test";
import assert from "node:assert/strict";
import {
  buildWsUrl,
  computeReconnectDelayMs,
  createEmptyMatchCursor,
  isLivePostReplayBall,
  mergeBallIntoFeed,
} from "./socketState.ts";
import type { Ball } from "./types.ts";

function makeBall(seq: number, matchId = "demo", runs = 1): Ball {
  return {
    match_id: matchId,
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

  const url2 = buildWsUrl("demo-run-2", 0, "ws://localhost:8080/ws/");
  assert.equal(url2, "ws://localhost:8080/ws?matchId=demo-run-2&since=0");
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

test("match restart cursor reset accepts seq=1 on the new match ID without freezing", () => {
  const oldCursor = createEmptyMatchCursor();
  const afterOld = mergeBallIntoFeed(
    oldCursor.balls,
    oldCursor.seenSeq,
    oldCursor.lastSeq,
    oldCursor.scoreboard,
    makeBall(42, "demo")
  );
  assert.equal(afterOld.lastSeq, 42);

  // On match_switch to new match ID, cursor resets so seq=1 is accepted cleanly
  const fresh = createEmptyMatchCursor();
  const afterSwitch = mergeBallIntoFeed(
    fresh.balls,
    fresh.seenSeq,
    fresh.lastSeq,
    fresh.scoreboard,
    makeBall(1, "demo-run-2", 4)
  );
  assert.equal(afterSwitch.inserted, true);
  assert.equal(afterSwitch.lastSeq, 1);
  assert.equal(afterSwitch.balls[0].match_id, "demo-run-2");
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
  const replayedWicket = { ...makeBall(15, "demo", 0), is_wicket: true };
  const merged = mergeBallIntoFeed([], new Set([14]), 14, null, replayedWicket);
  assert.equal(merged.inserted, true);
  assert.equal(isLivePostReplayBall(replayComplete, merged.inserted), false);

  // Once replay_complete arrives on the new socket, subsequent ball animates & alerts
  replayComplete = true;
  const liveBall = { ...makeBall(16, "demo", 4) };
  const mergedLive = mergeBallIntoFeed(merged.balls, merged.seenSeq, merged.lastSeq, null, liveBall);
  assert.equal(isLivePostReplayBall(replayComplete, mergedLive.inserted), true);
});
