"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { api, getStoredToken } from "./api";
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
  shouldRefetchLeaderboardOnWsUpdate,
  shouldRolloverGame,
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
  const gameNoRef = useRef<number | null>(null);
  const lbReqSeqRef = useRef<number>(0);
  const replayCompleteRef = useRef<boolean>(false);
  const scoreboardRef = useRef<Scoreboard | null>(null);
  const ballsRef = useRef<Ball[]>([]);
  const onWicketRef = useRef(onWicket);
  const onWsErrorRef = useRef(onWsError);

  onWicketRef.current = onWicket;
  onWsErrorRef.current = onWsError;

  const persist = useCallback(
    (
      nextSeq: number,
      nextScoreboard: Scoreboard | null,
      nextBalls: Ball[],
      nextGameNo: number | null = gameNoRef.current
    ) => {
      void saveCachedSnapshot(
        matchId,
        nextSeq,
        nextScoreboard,
        nextBalls,
        nextGameNo
      );
    },
    [matchId]
  );

  const updateLeaderboard = useCallback((entries: LeaderboardEntry[]) => {
    lbReqSeqRef.current += 1;
    setLeaderboard(entries);
  }, []);

  const rolloverToGame = useCallback(
    (nextGameNo: number, nextScoreboard: Scoreboard | null = null) => {
      gameNoRef.current = nextGameNo;
      lbReqSeqRef.current += 1;
      ballsRef.current = [];
      scoreboardRef.current = nextScoreboard;
      setBalls([]);
      setLiveBallSeqs(new Set());
      setInningsSummaries([]);
      setLeaderboard([]);
      setScoreboard(nextScoreboard);
      persist(lastSeqRef.current, nextScoreboard, [], nextGameNo);
    },
    [persist]
  );

  const mergeBall = useCallback(
    (ball: Ball, isLivePush: boolean, nextScoreboard?: Scoreboard) => {
      const merged = mergeBallIntoFeed(
        ballsRef.current,
        seenSeqRef.current,
        lastSeqRef.current,
        scoreboardRef.current,
        ball,
        nextScoreboard,
        gameNoRef.current
      );
      seenSeqRef.current = merged.seenSeq;
      if (merged.gameNo !== null) {
        gameNoRef.current = merged.gameNo;
      }
      if (merged.gameChanged) {
        lbReqSeqRef.current += 1;
        setInningsSummaries([]);
        setLeaderboard([]);
        setLiveBallSeqs(new Set());
      }
      if (nextScoreboard || merged.gameChanged) {
        scoreboardRef.current = merged.scoreboard;
        setScoreboard(merged.scoreboard);
      }
      if (!merged.inserted) {
        if (merged.lastSeq > lastSeqRef.current) {
          lastSeqRef.current = merged.lastSeq;
          setLastSeq(merged.lastSeq);
        }
        return false;
      }

      ballsRef.current = merged.balls;
      setBalls(merged.balls);
      lastSeqRef.current = merged.lastSeq;
      setLastSeq(merged.lastSeq);
      persist(merged.lastSeq, merged.scoreboard, merged.balls, merged.gameNo);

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

    // Reset per-match cursor refs on mount / matchId change
    const emptyCursor = createEmptyMatchCursor();
    seenSeqRef.current = emptyCursor.seenSeq;
    seenChatIdsRef.current = new Set();
    lastSeqRef.current = emptyCursor.lastSeq;
    gameNoRef.current = emptyCursor.gameNo;
    lbReqSeqRef.current += 1;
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

      const cachedGameNo =
        cached.gameNo ??
        cached.scoreboard?.game_no ??
        cached.balls[0]?.game_no ??
        null;
      gameNoRef.current = cachedGameNo;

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
      const hydrateLbReqSeq = ++lbReqSeqRef.current;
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
          const incomingGameNo = nextScoreboard.game_no ?? null;
          if (shouldRolloverGame(gameNoRef.current, incomingGameNo)) {
            lbReqSeqRef.current += 1;
            ballsRef.current = [];
            setBalls([]);
            setLiveBallSeqs(new Set());
            setInningsSummaries([]);
            setLeaderboard([]);
          }
          if (incomingGameNo !== null) {
            gameNoRef.current = incomingGameNo;
          }
          scoreboardRef.current = nextScoreboard;
          setScoreboard(nextScoreboard);
        }

        if (ballsRes.status === "fulfilled" && ballsRes.value.balls.length > 0) {
          const allRetained = ballsRes.value.balls;
          const maxRetainedSeq = allRetained.reduce(
            (max, b) => Math.max(max, b.seq),
            lastSeqRef.current
          );
          const maxRetainedGame = allRetained.reduce<number | null>(
            (max, b) =>
              typeof b.game_no === "number"
                ? max === null
                  ? b.game_no
                  : Math.max(max, b.game_no)
                : max,
            gameNoRef.current
          );
          const targetGameNo =
            nextScoreboard?.game_no ?? maxRetainedGame ?? gameNoRef.current;
          if (shouldRolloverGame(gameNoRef.current, targetGameNo)) {
            lbReqSeqRef.current += 1;
            ballsRef.current = [];
            setInningsSummaries([]);
            setLeaderboard([]);
            setLiveBallSeqs(new Set());
          }
          if (targetGameNo !== null) {
            gameNoRef.current = targetGameNo;
          }

          const currentGameBalls =
            targetGameNo !== null
              ? allRetained.filter(
                  (b) => b.game_no === undefined || b.game_no === targetGameNo
                )
              : allRetained;

          const map = new Map<number, Ball>();
          for (const b of ballsRef.current) {
            if (
              targetGameNo === null ||
              b.game_no === undefined ||
              b.game_no === targetGameNo
            ) {
              map.set(b.seq, b);
            }
          }
          for (const b of allRetained) {
            seenSeqRef.current.add(b.seq);
          }
          for (const b of currentGameBalls) {
            map.set(b.seq, b);
          }
          const merged = Array.from(map.values()).sort((a, b) => b.seq - a.seq);
          ballsRef.current = merged;
          setBalls(merged);
          const maxSeq = Math.max(
            maxRetainedSeq,
            nextScoreboard?.last_seq || 0
          );
          lastSeqRef.current = maxSeq;
          setLastSeq(maxSeq);
          persist(maxSeq, nextScoreboard, merged, gameNoRef.current);
        } else if (nextScoreboard) {
          const maxSeq = Math.max(
            lastSeqRef.current,
            nextScoreboard.last_seq || 0
          );
          lastSeqRef.current = maxSeq;
          setLastSeq(maxSeq);
          persist(maxSeq, nextScoreboard, ballsRef.current, gameNoRef.current);
        }

        if (
          lbRes.status === "fulfilled" &&
          hydrateLbReqSeq === lbReqSeqRef.current
        ) {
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
              game_no: s.game_no,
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
          if (shouldRolloverGame(gameNoRef.current, event.game_no)) {
            rolloverToGame(event.game_no as number, null);
          } else if (
            gameNoRef.current === null &&
            typeof event.game_no === "number"
          ) {
            gameNoRef.current = event.game_no;
            persist(nextSeq, scoreboardRef.current, ballsRef.current, event.game_no);
          }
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
          if (
            typeof event.game_no === "number" &&
            gameNoRef.current !== null &&
            event.game_no !== gameNoRef.current
          ) {
            break;
          }
          const nextBalls = ballsRef.current.map((b) =>
            b.seq === event.seq ? { ...b, commentary: event.commentary } : b
          );
          ballsRef.current = nextBalls;
          setBalls(nextBalls);
          persist(
            lastSeqRef.current,
            scoreboardRef.current,
            nextBalls,
            gameNoRef.current
          );
          break;
        }
        case "leaderboard_update": {
          const action = shouldRefetchLeaderboardOnWsUpdate(
            Boolean(getStoredToken()),
            gameNoRef.current,
            event.game_no
          );
          if (action === "ignore") {
            break;
          }
          if (action === "apply") {
            lbReqSeqRef.current += 1;
            setLeaderboard(event.leaderboard);
            break;
          }
          const reqSeq = ++lbReqSeqRef.current;
          void api
            .getLeaderboard(matchId)
            .then((res) => {
              if (disposed || reqSeq !== lbReqSeqRef.current) return;
              setLeaderboard(res.leaderboard);
            })
            .catch(() => {
              if (disposed || reqSeq !== lbReqSeqRef.current) return;
              setLeaderboard(event.leaderboard);
            });
          break;
        }
        case "innings_summary": {
          if (
            typeof event.game_no === "number" &&
            gameNoRef.current !== null &&
            event.game_no < gameNoRef.current
          ) {
            break;
          }
          if (shouldRolloverGame(gameNoRef.current, event.game_no)) {
            rolloverToGame(event.game_no as number, null);
          }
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
          const nextSeq = Math.max(
            lastSeqRef.current,
            event.scoreboard.last_seq || 0
          );
          lastSeqRef.current = nextSeq;
          setLastSeq(nextSeq);
          const incomingGameNo = event.scoreboard.game_no ?? null;
          if (
            incomingGameNo !== null &&
            gameNoRef.current !== null &&
            incomingGameNo < gameNoRef.current
          ) {
            break;
          }
          if (shouldRolloverGame(gameNoRef.current, incomingGameNo)) {
            rolloverToGame(incomingGameNo as number, event.scoreboard);
            break;
          }
          if (incomingGameNo !== null) {
            gameNoRef.current = incomingGameNo;
          }
          scoreboardRef.current = event.scoreboard;
          setScoreboard(event.scoreboard);
          persist(
            nextSeq,
            event.scoreboard,
            ballsRef.current,
            gameNoRef.current
          );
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
  }, [appendChatMessage, isHydrated, matchId, mergeBall, persist, rolloverToGame]);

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
    setLeaderboard: updateLeaderboard,
  };
}
