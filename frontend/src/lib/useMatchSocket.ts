"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { api } from "./api";
import {
  getLastSeqSync,
  loadCachedSnapshot,
  saveCachedSnapshot,
} from "./offlineCache";
import {
  buildWsUrl,
  computeReconnectDelayMs,
  createEmptyMatchCursor,
  isLivePostReplayBall,
  mergeBallIntoFeed,
} from "./socketState";
import type {
  Ball,
  ChatMessage,
  ConnectionStatus,
  LeaderboardEntry,
  Scoreboard,
  WsEvent,
  WsInningsSummaryEvent,
} from "./types";

export interface UseMatchSocketOptions {
  matchId: string;
  onWicket?: (ball: Ball) => void;
  onWsError?: (code: string, message: string) => void;
  onMatchSwitch?: (newMatchId: string) => void;
}

export interface UseMatchSocketState {
  scoreboard: Scoreboard | null;
  balls: Ball[];
  liveBallSeqs: Set<number>;
  chatMessages: ChatMessage[];
  leaderboard: LeaderboardEntry[];
  inningsSummaries: WsInningsSummaryEvent[];
  connectionStatus: ConnectionStatus;
  lastSeq: number;
  isHydrated: boolean;
  isInitialLoading: boolean;
  appendChatMessage: (msg: ChatMessage) => void;
  setLeaderboard: (entries: LeaderboardEntry[]) => void;
}

export function useMatchSocket({
  matchId,
  onWicket,
  onWsError,
  onMatchSwitch,
}: UseMatchSocketOptions): UseMatchSocketState {
  const [scoreboard, setScoreboard] = useState<Scoreboard | null>(null);
  const [balls, setBalls] = useState<Ball[]>([]);
  const [liveBallSeqs, setLiveBallSeqs] = useState<Set<number>>(() => new Set());
  const [chatMessages, setChatMessages] = useState<ChatMessage[]>([]);
  const [leaderboard, setLeaderboard] = useState<LeaderboardEntry[]>([]);
  const [inningsSummaries, setInningsSummaries] = useState<WsInningsSummaryEvent[]>([]);
  const [connectionStatus, setConnectionStatus] =
    useState<ConnectionStatus>("reconnecting");
  const [lastSeq, setLastSeq] = useState<number>(0);
  const [isHydrated, setIsHydrated] = useState(false);
  const [isInitialLoading, setIsInitialLoading] = useState(true);

  const seenSeqRef = useRef<Set<number>>(new Set());
  const seenChatIdsRef = useRef<Set<number>>(new Set());
  const lastSeqRef = useRef<number>(0);
  const replayCompleteRef = useRef<boolean>(false);
  const scoreboardRef = useRef<Scoreboard | null>(null);
  const ballsRef = useRef<Ball[]>([]);
  const onWicketRef = useRef(onWicket);
  const onWsErrorRef = useRef(onWsError);
  const onMatchSwitchRef = useRef(onMatchSwitch);

  onWicketRef.current = onWicket;
  onWsErrorRef.current = onWsError;
  onMatchSwitchRef.current = onMatchSwitch;

  const persist = useCallback(
    (nextSeq: number, nextScoreboard: Scoreboard | null, nextBalls: Ball[]) => {
      void saveCachedSnapshot(matchId, nextSeq, nextScoreboard, nextBalls);
    },
    [matchId]
  );

  const mergeBall = useCallback(
    (ball: Ball, isLivePush: boolean, nextScoreboard?: Scoreboard) => {
      const merged = mergeBallIntoFeed(
        ballsRef.current,
        seenSeqRef.current,
        lastSeqRef.current,
        scoreboardRef.current,
        ball,
        nextScoreboard
      );
      seenSeqRef.current = merged.seenSeq;
      if (nextScoreboard) {
        scoreboardRef.current = merged.scoreboard;
        setScoreboard(merged.scoreboard);
      }
      if (!merged.inserted) {
        return false;
      }

      ballsRef.current = merged.balls;
      setBalls(merged.balls);
      lastSeqRef.current = merged.lastSeq;
      setLastSeq(merged.lastSeq);
      persist(merged.lastSeq, merged.scoreboard, merged.balls);

      if (isLivePostReplayBall(isLivePush, merged.inserted)) {
        setLiveBallSeqs((prev) => {
          const next = new Set(prev);
          next.add(ball.seq);
          if (next.size > 30) {
            const oldest = next.values().next().value;
            if (typeof oldest === "number") next.delete(oldest);
          }
          return next;
        });
        if (ball.is_wicket && onWicketRef.current) {
          onWicketRef.current(ball);
        }
      }
      return true;
    },
    [persist]
  );

  const appendChatMessage = useCallback((msg: ChatMessage) => {
    if (seenChatIdsRef.current.has(msg.id)) return;
    seenChatIdsRef.current.add(msg.id);
    setChatMessages((prev) => [...prev.slice(-199), msg]);
  }, []);

  // Hydrate from IndexedDB/localStorage and fetch initial REST state
  useEffect(() => {
    let cancelled = false;

    // Reset per-match cursor refs when switching to a new match ID
    const emptyCursor = createEmptyMatchCursor();
    seenSeqRef.current = emptyCursor.seenSeq;
    seenChatIdsRef.current = new Set();
    lastSeqRef.current = emptyCursor.lastSeq;
    replayCompleteRef.current = false;
    scoreboardRef.current = emptyCursor.scoreboard;
    ballsRef.current = emptyCursor.balls;
    setLastSeq(0);
    setBalls([]);
    setLiveBallSeqs(new Set());
    setScoreboard(null);
    setChatMessages([]);
    setInningsSummaries([]);
    setIsHydrated(false);
    setIsInitialLoading(true);

    async function hydrate() {
      const cached = await loadCachedSnapshot(matchId);
      if (cancelled) return;

      if (cached.balls.length > 0) {
        const sorted = [...cached.balls].sort((a, b) => b.seq - a.seq);
        sorted.forEach((b) => seenSeqRef.current.add(b.seq));
        ballsRef.current = sorted;
        setBalls(sorted);
      }
      if (cached.scoreboard) {
        scoreboardRef.current = cached.scoreboard;
        setScoreboard(cached.scoreboard);
      }
      if (cached.lastSeq > 0) {
        lastSeqRef.current = cached.lastSeq;
        setLastSeq(cached.lastSeq);
      }
      setIsHydrated(true);

      // Fetch scoreboard, balls, leaderboard, chat history, and innings summaries in parallel
      try {
        const [sbRes, ballsRes, lbRes, chatRes, summariesRes] =
          await Promise.allSettled([
            api.getScoreboard(matchId),
            api.getBalls(matchId, 0),
            api.getLeaderboard(matchId),
            api.getChatMessages(matchId, 50),
            api.getSummaries(matchId),
          ]);
        if (cancelled) return;

        let nextScoreboard = scoreboardRef.current;
        if (sbRes.status === "fulfilled") {
          nextScoreboard = sbRes.value;
          scoreboardRef.current = nextScoreboard;
          setScoreboard(nextScoreboard);
        }

        if (ballsRes.status === "fulfilled" && ballsRes.value.balls.length > 0) {
          const map = new Map<number, Ball>();
          for (const b of ballsRef.current) map.set(b.seq, b);
          for (const b of ballsRes.value.balls) {
            seenSeqRef.current.add(b.seq);
            map.set(b.seq, b);
          }
          const merged = Array.from(map.values()).sort((a, b) => b.seq - a.seq);
          ballsRef.current = merged;
          setBalls(merged);
          const maxSeq = merged[0]?.seq ?? lastSeqRef.current;
          lastSeqRef.current = maxSeq;
          setLastSeq(maxSeq);
          persist(maxSeq, nextScoreboard, merged);
        } else if (nextScoreboard) {
          persist(
            Math.max(lastSeqRef.current, nextScoreboard.last_seq || 0),
            nextScoreboard,
            ballsRef.current
          );
        }

        if (lbRes.status === "fulfilled") {
          setLeaderboard(lbRes.value.leaderboard);
        }

        if (chatRes.status === "fulfilled") {
          const msgs = chatRes.value.messages;
          msgs.forEach((m) => seenChatIdsRef.current.add(m.id));
          setChatMessages(msgs);
        }

        if (summariesRes.status === "fulfilled") {
          const mapped: WsInningsSummaryEvent[] = summariesRes.value.summaries.map(
            (s) => ({
              type: "innings_summary",
              match_id: s.match_id,
              innings: s.innings,
              highlights: s.highlights,
            })
          );
          setInningsSummaries(mapped);
        }
      } catch {
        // Offline or backend unavailable; cached state remains visible
      } finally {
        if (!cancelled) {
          setIsInitialLoading(false);
        }
      }
    }

    void hydrate();
    return () => {
      cancelled = true;
    };
  }, [matchId, persist]);

  // Resilient WebSocket connection with exponential backoff + online/offline listeners
  useEffect(() => {
    if (!isHydrated) return;

    let socket: WebSocket | null = null;
    let reconnectTimer: ReturnType<typeof setTimeout> | null = null;
    let retryAttempt = 0;
    let disposed = false;

    const clearTimer = () => {
      if (reconnectTimer) {
        clearTimeout(reconnectTimer);
        reconnectTimer = null;
      }
    };

    const scheduleReconnect = () => {
      if (disposed) return;
      clearTimer();
      if (typeof navigator !== "undefined" && !navigator.onLine) {
        setConnectionStatus("offline");
        return;
      }
      setConnectionStatus("reconnecting");
      const delay = computeReconnectDelayMs(retryAttempt);
      retryAttempt += 1;
      reconnectTimer = setTimeout(connect, delay);
    };

    const handleEvent = (event: WsEvent) => {
      switch (event.type) {
        case "replay_complete": {
          replayCompleteRef.current = true;
          const nextSeq = Math.max(lastSeqRef.current, event.last_seq || 0);
          lastSeqRef.current = nextSeq;
          setLastSeq(nextSeq);
          break;
        }
        case "ball": {
          const {
            type: _type,
            scoreboard: nextScoreboard,
            ...ballData
          } = event;
          void _type;
          mergeBall(ballData, replayCompleteRef.current, nextScoreboard);
          break;
        }
        case "commentary_update": {
          const nextBalls = ballsRef.current.map((b) =>
            b.seq === event.seq ? { ...b, commentary: event.commentary } : b
          );
          ballsRef.current = nextBalls;
          setBalls(nextBalls);
          persist(lastSeqRef.current, scoreboardRef.current, nextBalls);
          break;
        }
        case "leaderboard_update": {
          setLeaderboard(event.leaderboard);
          break;
        }
        case "innings_summary": {
          setInningsSummaries((prev) => {
            if (prev.some((s) => s.innings === event.innings)) {
              return prev.map((s) =>
                s.innings === event.innings ? event : s
              );
            }
            return [event, ...prev];
          });
          break;
        }
        case "chat_message": {
          appendChatMessage({
            id: event.id,
            match_id: event.match_id,
            user_id: event.user_id,
            user_name: event.user_name,
            text: event.text,
            created_at: event.created_at,
          });
          break;
        }
        case "scoreboard": {
          scoreboardRef.current = event.scoreboard;
          setScoreboard(event.scoreboard);
          const nextSeq = Math.max(
            lastSeqRef.current,
            event.scoreboard.last_seq || 0
          );
          lastSeqRef.current = nextSeq;
          setLastSeq(nextSeq);
          persist(nextSeq, event.scoreboard, ballsRef.current);
          break;
        }
        case "match_switch": {
          if (event.new_match_id && event.new_match_id !== matchId) {
            onMatchSwitchRef.current?.(event.new_match_id);
          }
          break;
        }
        case "error": {
          onWsErrorRef.current?.(event.code, event.message);
          break;
        }
      }
    };

    const connect = () => {
      if (disposed) return;
      if (typeof navigator !== "undefined" && !navigator.onLine) {
        setConnectionStatus("offline");
        return;
      }

      // Reset replay gate on every connection/reconnection attempt
      replayCompleteRef.current = false;

      const since = Math.max(lastSeqRef.current, getLastSeqSync(matchId));
      const url = buildWsUrl(matchId, since);

      try {
        socket = new WebSocket(url);
      } catch {
        scheduleReconnect();
        return;
      }

      socket.onopen = () => {
        if (disposed) return;
        retryAttempt = 0;
        replayCompleteRef.current = false;
        setConnectionStatus("live");
      };

      socket.onmessage = (message) => {
        if (disposed) return;
        try {
          const parsed = JSON.parse(message.data as string) as WsEvent;
          if (parsed && typeof parsed.type === "string") {
            handleEvent(parsed);
          }
        } catch {
          // Ignore malformed payloads
        }
      };

      socket.onerror = () => {
        // onclose will handle reconnection
      };

      socket.onclose = () => {
        if (disposed) return;
        scheduleReconnect();
      };
    };

    const handleOnline = () => {
      if (disposed) return;
      retryAttempt = 0;
      setConnectionStatus("reconnecting");
      connect();
    };

    const handleOffline = () => {
      clearTimer();
      if (socket) {
        try {
          socket.close();
        } catch {
          // Ignore close error
        }
      }
      setConnectionStatus("offline");
    };

    window.addEventListener("online", handleOnline);
    window.addEventListener("offline", handleOffline);

    connect();

    return () => {
      disposed = true;
      clearTimer();
      window.removeEventListener("online", handleOnline);
      window.removeEventListener("offline", handleOffline);
      if (socket) {
        socket.onopen = null;
        socket.onmessage = null;
        socket.onerror = null;
        socket.onclose = null;
        try {
          socket.close();
        } catch {
          // Ignore close error
        }
      }
    };
  }, [appendChatMessage, isHydrated, matchId, mergeBall, persist]);

  return {
    scoreboard,
    balls,
    liveBallSeqs,
    chatMessages,
    leaderboard,
    inningsSummaries,
    connectionStatus,
    lastSeq,
    isHydrated,
    isInitialLoading,
    appendChatMessage,
    setLeaderboard,
  };
}
