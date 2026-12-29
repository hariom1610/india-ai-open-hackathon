import type { Ball, Scoreboard } from "./types";

const DB_NAME = "krikbuzz_offline_db";
const DB_VERSION = 1;
const STORE_NAME = "match_cache";
const MAX_CACHED_BALLS = 50;

const LAST_SEQ_PREFIX = "krikbuzz_last_seq_";
const GAME_NO_PREFIX = "krikbuzz_game_no_";
const SCOREBOARD_PREFIX = "krikbuzz_scoreboard_";
const BALLS_PREFIX = "krikbuzz_balls_";

export interface CachedMatchSnapshot {
  matchId: string;
  lastSeq: number;
  gameNo: number | null;
  scoreboard: Scoreboard | null;
  balls: Ball[];
  updatedAt: number;
}

function openDb(): Promise<IDBDatabase | null> {
  if (typeof window === "undefined" || !("indexedDB" in window)) {
    return Promise.resolve(null);
  }
  return new Promise((resolve) => {
    try {
      const req = window.indexedDB.open(DB_NAME, DB_VERSION);
      req.onupgradeneeded = () => {
        const db = req.result;
        if (!db.objectStoreNames.contains(STORE_NAME)) {
          db.createObjectStore(STORE_NAME, { keyPath: "matchId" });
        }
      };
      req.onsuccess = () => resolve(req.result);
      req.onerror = () => resolve(null);
    } catch {
      resolve(null);
    }
  });
}

export function getLastSeqSync(matchId: string): number {
  if (typeof window === "undefined") return 0;
  try {
    const raw = window.localStorage.getItem(`${LAST_SEQ_PREFIX}${matchId}`);
    const parsed = raw ? Number(raw) : 0;
    return Number.isFinite(parsed) && parsed > 0 ? parsed : 0;
  } catch {
    return 0;
  }
}

export function setLastSeqSync(matchId: string, seq: number): void {
  if (typeof window === "undefined") return;
  try {
    const current = getLastSeqSync(matchId);
    if (seq > current) {
      window.localStorage.setItem(`${LAST_SEQ_PREFIX}${matchId}`, String(seq));
    }
  } catch {
    // Ignore storage errors
  }
}

export function getGameNoSync(matchId: string): number | null {
  if (typeof window === "undefined") return null;
  try {
    const raw = window.localStorage.getItem(`${GAME_NO_PREFIX}${matchId}`);
    if (!raw) return null;
    const parsed = Number(raw);
    return Number.isInteger(parsed) && parsed >= 1 ? parsed : null;
  } catch {
    return null;
  }
}

export function setGameNoSync(matchId: string, gameNo: number): void {
  if (typeof window === "undefined") return;
  if (!Number.isInteger(gameNo) || gameNo < 1) return;
  try {
    const current = getGameNoSync(matchId);
    if (current === null || gameNo >= current) {
      window.localStorage.setItem(`${GAME_NO_PREFIX}${matchId}`, String(gameNo));
    }
  } catch {
    // Ignore storage errors
  }
}

function normalizeSnapshotBalls(balls: Ball[], gameNo: number | null): Ball[] {
  if (!Array.isArray(balls)) return [];
  const filtered =
    gameNo !== null
      ? balls.filter((b) => b.game_no === undefined || b.game_no === gameNo)
      : balls;
  return filtered.sort((a, b) => b.seq - a.seq).slice(0, MAX_CACHED_BALLS);
}

export function readSnapshotSync(matchId: string): CachedMatchSnapshot {
  if (typeof window === "undefined") {
    return {
      matchId,
      lastSeq: 0,
      gameNo: null,
      scoreboard: null,
      balls: [],
      updatedAt: 0,
    };
  }
  try {
    const lastSeq = getLastSeqSync(matchId);
    const sbRaw = window.localStorage.getItem(`${SCOREBOARD_PREFIX}${matchId}`);
    const ballsRaw = window.localStorage.getItem(`${BALLS_PREFIX}${matchId}`);
    const scoreboard = sbRaw ? (JSON.parse(sbRaw) as Scoreboard) : null;
    const parsedBalls = ballsRaw ? (JSON.parse(ballsRaw) as Ball[]) : [];
    const gameNo =
      getGameNoSync(matchId) ??
      scoreboard?.game_no ??
      (Array.isArray(parsedBalls) ? parsedBalls[0]?.game_no ?? null : null);
    const safeScoreboard =
      scoreboard &&
      gameNo !== null &&
      scoreboard.game_no !== undefined &&
      scoreboard.game_no < gameNo
        ? null
        : scoreboard;
    return {
      matchId,
      lastSeq,
      gameNo,
      scoreboard: safeScoreboard,
      balls: normalizeSnapshotBalls(parsedBalls, gameNo),
      updatedAt: Date.now(),
    };
  } catch {
    return {
      matchId,
      lastSeq: 0,
      gameNo: null,
      scoreboard: null,
      balls: [],
      updatedAt: 0,
    };
  }
}

export async function loadCachedSnapshot(
  matchId: string
): Promise<CachedMatchSnapshot> {
  const syncFallback = readSnapshotSync(matchId);
  const db = await openDb();
  if (!db) return syncFallback;

  return new Promise((resolve) => {
    try {
      const tx = db.transaction(STORE_NAME, "readonly");
      const store = tx.objectStore(STORE_NAME);
      const req = store.get(matchId);
      req.onsuccess = () => {
        const record = req.result as CachedMatchSnapshot | undefined;
        if (record && record.lastSeq >= syncFallback.lastSeq) {
          const resolvedGameNo =
            record.gameNo ??
            syncFallback.gameNo ??
            record.scoreboard?.game_no ??
            (Array.isArray(record.balls) ? record.balls[0]?.game_no ?? null : null);
          resolve({
            ...record,
            gameNo: resolvedGameNo,
            balls: normalizeSnapshotBalls(record.balls, resolvedGameNo),
          });
        } else {
          resolve(syncFallback);
        }
      };
      req.onerror = () => resolve(syncFallback);
    } catch {
      resolve(syncFallback);
    }
  });
}

export async function saveCachedSnapshot(
  matchId: string,
  lastSeq: number,
  scoreboard: Scoreboard | null,
  balls: Ball[],
  gameNo?: number | null
): Promise<void> {
  if (typeof window === "undefined") return;

  const existingGameNo = getGameNoSync(matchId);
  const candidateGameNo =
    gameNo ?? scoreboard?.game_no ?? balls[0]?.game_no ?? existingGameNo;
  const resolvedGameNo =
    existingGameNo !== null && candidateGameNo !== null
      ? Math.max(existingGameNo, candidateGameNo)
      : candidateGameNo;
  const safeLastSeq = Math.max(getLastSeqSync(matchId), lastSeq);
  const trimmedBalls = normalizeSnapshotBalls(balls, resolvedGameNo);
  const safeScoreboard =
    scoreboard &&
    resolvedGameNo !== null &&
    scoreboard.game_no !== undefined &&
    scoreboard.game_no < resolvedGameNo
      ? null
      : scoreboard;

  const snapshot: CachedMatchSnapshot = {
    matchId,
    lastSeq: safeLastSeq,
    gameNo: resolvedGameNo,
    scoreboard: safeScoreboard,
    balls: trimmedBalls,
    updatedAt: Date.now(),
  };

  try {
    setLastSeqSync(matchId, safeLastSeq);
    if (resolvedGameNo !== null) {
      setGameNoSync(matchId, resolvedGameNo);
    }
    if (safeScoreboard) {
      window.localStorage.setItem(
        `${SCOREBOARD_PREFIX}${matchId}`,
        JSON.stringify(safeScoreboard)
      );
    } else if (
      existingGameNo !== null &&
      resolvedGameNo !== null &&
      resolvedGameNo > existingGameNo
    ) {
      window.localStorage.removeItem(`${SCOREBOARD_PREFIX}${matchId}`);
    }
    window.localStorage.setItem(
      `${BALLS_PREFIX}${matchId}`,
      JSON.stringify(trimmedBalls)
    );
  } catch {
    // Ignore storage quota errors
  }

  const db = await openDb();
  if (!db) return;

  try {
    const tx = db.transaction(STORE_NAME, "readwrite");
    tx.objectStore(STORE_NAME).put(snapshot);
  } catch {
    // Ignore IndexedDB write errors
  }
}
