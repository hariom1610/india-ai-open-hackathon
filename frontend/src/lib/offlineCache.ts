import type { Ball, Scoreboard } from "./types";

const DB_NAME = "krikbuzz_offline_db";
const DB_VERSION = 1;
const STORE_NAME = "match_cache";
const MAX_CACHED_BALLS = 50;

const LAST_SEQ_PREFIX = "krikbuzz_last_seq_";
const SCOREBOARD_PREFIX = "krikbuzz_scoreboard_";
const BALLS_PREFIX = "krikbuzz_balls_";

export interface CachedMatchSnapshot {
  matchId: string;
  lastSeq: number;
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

export function readSnapshotSync(matchId: string): CachedMatchSnapshot {
  if (typeof window === "undefined") {
    return { matchId, lastSeq: 0, scoreboard: null, balls: [], updatedAt: 0 };
  }
  try {
    const lastSeq = getLastSeqSync(matchId);
    const sbRaw = window.localStorage.getItem(`${SCOREBOARD_PREFIX}${matchId}`);
    const ballsRaw = window.localStorage.getItem(`${BALLS_PREFIX}${matchId}`);
    const scoreboard = sbRaw ? (JSON.parse(sbRaw) as Scoreboard) : null;
    const balls = ballsRaw ? (JSON.parse(ballsRaw) as Ball[]) : [];
    return {
      matchId,
      lastSeq,
      scoreboard,
      balls: Array.isArray(balls) ? balls.slice(0, MAX_CACHED_BALLS) : [],
      updatedAt: Date.now(),
    };
  } catch {
    return { matchId, lastSeq: 0, scoreboard: null, balls: [], updatedAt: 0 };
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
          resolve({
            ...record,
            balls: Array.isArray(record.balls)
              ? record.balls.slice(0, MAX_CACHED_BALLS)
              : [],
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
  balls: Ball[]
): Promise<void> {
  if (typeof window === "undefined") return;

  const trimmedBalls = [...balls]
    .sort((a, b) => b.seq - a.seq)
    .slice(0, MAX_CACHED_BALLS);

  const snapshot: CachedMatchSnapshot = {
    matchId,
    lastSeq,
    scoreboard,
    balls: trimmedBalls,
    updatedAt: Date.now(),
  };

  try {
    setLastSeqSync(matchId, lastSeq);
    if (scoreboard) {
      window.localStorage.setItem(
        `${SCOREBOARD_PREFIX}${matchId}`,
        JSON.stringify(scoreboard)
      );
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
