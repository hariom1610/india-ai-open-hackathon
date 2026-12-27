"use client";

import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import {
  Activity,
  MessageSquare,
  ShieldCheck,
  Sparkles,
  Trophy,
  WifiOff,
  X,
} from "lucide-react";
import { api, clearStoredAuth, getStoredUser } from "@/lib/api";
import {
  getWicketAlertPreference,
  requestWicketAlertPermission,
  setWicketAlertPreference,
  triggerWicketNotification,
} from "@/lib/notifications";
import { useMatchSocket } from "@/lib/useMatchSocket";
import type { AuthResponse, Ball, UserProfile } from "@/lib/types";
import { AdminTab } from "./AdminTab";
import { AskTab } from "./AskTab";
import { AuthModal } from "./AuthModal";
import { ChatTab } from "./ChatTab";
import { LiveFeedTab } from "./LiveFeedTab";
import { TransitionPanel } from "./motion";
import { PredictTab } from "./PredictTab";
import { ScoreboardHeader } from "./ScoreboardHeader";

type TabId = "live" | "predict" | "chat" | "ask" | "admin";

interface Toast {
  id: number;
  kind: "info" | "success" | "warning" | "error";
  message: string;
}

export function MatchClient({ matchId = "demo" }: { matchId?: string }) {
  const [activeMatchId, setActiveMatchId] = useState<string>(matchId);
  const [activeTab, setActiveTab] = useState<TabId>("live");
  const [user, setUser] = useState<UserProfile | null>(null);
  const [authModalOpen, setAuthModalOpen] = useState(false);
  const [wicketAlertsEnabled, setWicketAlertsEnabled] = useState(false);
  const [toasts, setToasts] = useState<Toast[]>([]);
  const tabRefs = useRef<Partial<Record<TabId, HTMLButtonElement | null>>>({});
  const tablistRef = useRef<HTMLDivElement | null>(null);
  const [pillStyle, setPillStyle] = useState<{ left: number; width: number; ready: boolean }>({
    left: 0,
    width: 0,
    ready: false,
  });

  const pushToast = useCallback(
    (message: string, kind: Toast["kind"] = "info") => {
      const id = Date.now() + Math.floor(Math.random() * 1000);
      setToasts((prev) => [...prev.slice(-2), { id, kind, message }]);
      setTimeout(() => {
        setToasts((prev) => prev.filter((t) => t.id !== id));
      }, 4500);
    },
    []
  );

  // Restore user and alert preferences safely on client + record at most 1 visit per browser per day
  useEffect(() => {
    setUser(getStoredUser());
    setWicketAlertsEnabled(getWicketAlertPreference());
    try {
      const today = new Date().toISOString().slice(0, 10);
      const lastDate = window.localStorage.getItem("krikbuzz_last_visit_date");
      if (lastDate !== today) {
        const returning = Boolean(window.localStorage.getItem("krikbuzz_has_visited"));
        window.localStorage.setItem("krikbuzz_has_visited", "1");
        window.localStorage.setItem("krikbuzz_last_visit_date", today);
        void api.recordVisit(returning).catch(() => undefined);
      }
    } catch {
      // Ignore storage errors
    }
  }, []);

  // Automatically sign user out when an authenticated API call returns 401
  useEffect(() => {
    const onAuthExpired = () => {
      clearStoredAuth();
      setUser(null);
      pushToast("Your session expired. Please sign in again.", "warning");
    };
    window.addEventListener("krikbuzz:auth-expired", onAuthExpired);
    return () => window.removeEventListener("krikbuzz:auth-expired", onAuthExpired);
  }, [pushToast]);

  const wicketAlertsRef = useRef(wicketAlertsEnabled);
  wicketAlertsRef.current = wicketAlertsEnabled;

  const handleWicket = useCallback(
    (ball: Ball) => {
      pushToast(
        `WICKET! ${ball.batter} OUT (${ball.over_num}.${ball.ball_in_over})`,
        "warning"
      );
      if (wicketAlertsRef.current) {
        void triggerWicketNotification(ball);
      }
    },
    [pushToast]
  );

  const handleWsError = useCallback(
    (_code: string, message: string) => {
      pushToast(message, "error");
    },
    [pushToast]
  );

  const handleMatchSwitch = useCallback(
    (newMatchId: string) => {
      setActiveMatchId(newMatchId);
      pushToast("New match started — switched to live feed.", "info");
    },
    [pushToast]
  );

  const {
    scoreboard,
    balls,
    chatMessages,
    leaderboard,
    inningsSummaries,
    connectionStatus,
    isInitialLoading,
    appendChatMessage,
    setLeaderboard,
  } = useMatchSocket({
    matchId: activeMatchId,
    onWicket: handleWicket,
    onWsError: handleWsError,
    onMatchSwitch: handleMatchSwitch,
  });

  const tabs = useMemo(() => {
    const base: { id: TabId; label: string; shortLabel: string; icon: typeof Activity }[] = [
      { id: "live", label: "Live Feed", shortLabel: "Live", icon: Activity },
      {
        id: "predict",
        label: "Predict & Leaderboard",
        shortLabel: "Predict",
        icon: Trophy,
      },
      { id: "chat", label: "Fan Chat", shortLabel: "Chat", icon: MessageSquare },
      { id: "ask", label: "Ask the Match", shortLabel: "Ask", icon: Sparkles },
    ];
    if (user?.role === "admin") {
      base.push({
        id: "admin",
        label: "Admin",
        shortLabel: "Admin",
        icon: ShieldCheck,
      });
    }
    return base;
  }, [user?.role]);

  // Ensure activeTab stays valid if user signs out of admin
  useEffect(() => {
    if (activeTab === "admin" && user?.role !== "admin") {
      setActiveTab("live");
    }
  }, [activeTab, user?.role]);

  // Sliding highlight behind the active tab
  const updatePill = useCallback(() => {
    const btn = tabRefs.current[activeTab];
    const container = tablistRef.current;
    if (!btn || !container) return;
    setPillStyle({
      left: btn.offsetLeft,
      width: btn.offsetWidth,
      ready: true,
    });
  }, [activeTab]);

  useLayoutEffect(() => {
    updatePill();
  }, [updatePill, tabs.length]);

  useEffect(() => {
    window.addEventListener("resize", updatePill);
    return () => window.removeEventListener("resize", updatePill);
  }, [updatePill]);

  const handleToggleWicketAlerts = async () => {
    if (wicketAlertsEnabled) {
      setWicketAlertsEnabled(false);
      setWicketAlertPreference(false);
      pushToast("Wicket alerts turned off.", "info");
      return;
    }

    const permission = await requestWicketAlertPermission();
    if (permission === "granted") {
      setWicketAlertsEnabled(true);
      setWicketAlertPreference(true);
      pushToast("Wicket alerts enabled.", "success");
    } else if (permission === "unsupported") {
      pushToast("Notifications are not supported in this browser.", "warning");
    } else {
      pushToast(
        "Notification permission was denied. Enable it in browser settings.",
        "warning"
      );
    }
  };

  const handleAuthSuccess = (auth: AuthResponse) => {
    setUser(auth.user);
    pushToast(`Welcome, ${auth.user.name}.`, "success");
  };

  const handleLogout = () => {
    clearStoredAuth();
    setUser(null);
    pushToast("Signed out.", "info");
  };

  const handleTabKeyDown = (
    e: React.KeyboardEvent<HTMLButtonElement>,
    index: number
  ) => {
    let nextIndex: number | null = null;
    if (e.key === "ArrowRight") nextIndex = (index + 1) % tabs.length;
    if (e.key === "ArrowLeft")
      nextIndex = (index - 1 + tabs.length) % tabs.length;
    if (e.key === "Home") nextIndex = 0;
    if (e.key === "End") nextIndex = tabs.length - 1;

    if (nextIndex !== null) {
      e.preventDefault();
      const target = tabs[nextIndex];
      setActiveTab(target.id);
      tabRefs.current[target.id]?.focus();
    }
  };

  return (
    <div className="min-h-screen flex flex-col bg-canvas text-ink">
      <ScoreboardHeader
        scoreboard={scoreboard}
        recentBalls={balls}
        connectionStatus={connectionStatus}
        user={user}
        wicketAlertsEnabled={wicketAlertsEnabled}
        onToggleWicketAlerts={() => void handleToggleWicketAlerts()}
        onOpenAuth={() => setAuthModalOpen(true)}
        onLogout={handleLogout}
        isLoading={isInitialLoading}
      />

      {/* Offline Banner */}
      {connectionStatus === "offline" && (
        <div
          role="status"
          className="border-b border-wicket-line bg-wicket-tint px-4 py-2 text-center text-xs font-medium text-wicket"
        >
          <span className="inline-flex items-center gap-1.5">
            <WifiOff className="h-3.5 w-3.5" aria-hidden="true" />
            Offline — viewing cached scorecard. Missed balls will replay automatically when you reconnect.
          </span>
        </div>
      )}

      {/* Main Content Container */}
      <main className="mx-auto w-full max-w-5xl flex-1 px-3 py-4 sm:px-6 sm:py-5 pb-12">
        {/* Keyboard-accessible Tablist with Sliding Active Background */}
        <div
          ref={tablistRef}
          role="tablist"
          aria-label="Match sections"
          className="kb-surface relative mb-5 flex items-center gap-1 overflow-x-auto rounded-xl p-1"
        >
          {pillStyle.ready && (
            <span
              aria-hidden="true"
              className="pointer-events-none absolute top-1 bottom-1 rounded-lg bg-primary transition-all duration-200 ease-out"
              style={{
                left: `${pillStyle.left}px`,
                width: `${pillStyle.width}px`,
              }}
            />
          )}
          {tabs.map((tab, idx) => {
            const Icon = tab.icon;
            const selected = activeTab === tab.id;
            return (
              <button
                key={tab.id}
                ref={(el) => {
                  tabRefs.current[tab.id] = el;
                }}
                id={`tab-${tab.id}`}
                role="tab"
                type="button"
                aria-selected={selected}
                aria-controls={`panel-${tab.id}`}
                tabIndex={selected ? 0 : -1}
                onClick={() => setActiveTab(tab.id)}
                onKeyDown={(e) => handleTabKeyDown(e, idx)}
                className={`relative z-10 inline-flex flex-1 items-center justify-center gap-1.5 whitespace-nowrap rounded-lg px-2.5 py-2 text-xs font-semibold transition-colors duration-150 sm:px-3 sm:text-sm ${
                  selected
                    ? "text-on-accent"
                    : "text-muted hover:text-ink"
                }`}
              >
                <Icon className="h-4 w-4 shrink-0" aria-hidden="true" />
                <span className="hidden sm:inline">{tab.label}</span>
                <span className="sm:hidden">{tab.shortLabel}</span>
              </button>
            );
          })}
        </div>

        {/* Active Tab Panel with TransitionPanel */}
        <div
          id={`panel-${activeTab}`}
          role="tabpanel"
          aria-labelledby={`tab-${activeTab}`}
          tabIndex={0}
          className="focus:outline-none"
        >
          <TransitionPanel activeKey={activeTab}>
            {activeTab === "live" && (
              <LiveFeedTab
                scoreboard={scoreboard}
                balls={balls}
                inningsSummaries={inningsSummaries}
                isLoading={isInitialLoading}
              />
            )}
            {activeTab === "predict" && (
              <PredictTab
                matchId={activeMatchId}
                scoreboard={scoreboard}
                balls={balls}
                leaderboard={leaderboard}
                user={user}
                onRequireAuth={() => setAuthModalOpen(true)}
                onLeaderboardRefresh={setLeaderboard}
              />
            )}
            {activeTab === "chat" && (
              <ChatTab
                matchId={activeMatchId}
                messages={chatMessages}
                user={user}
                onRequireAuth={() => setAuthModalOpen(true)}
                onMessageSent={appendChatMessage}
              />
            )}
            {activeTab === "ask" && <AskTab matchId={activeMatchId} />}
            {activeTab === "admin" && user?.role === "admin" && (
              <AdminTab
                matchId={activeMatchId}
                scoreboard={scoreboard}
                recentBalls={balls}
              />
            )}
          </TransitionPanel>
        </div>
      </main>

      {/* Toasts */}
      {toasts.length > 0 && (
        <div
          aria-live="polite"
          className="fixed bottom-4 right-4 z-50 flex w-[calc(100%-2rem)] max-w-sm flex-col gap-2"
        >
          {toasts.map((toast) => {
            const palette =
              toast.kind === "success"
                ? "border-primary-line bg-primary-tint text-primary"
                : toast.kind === "warning"
                ? "border-six-line bg-six-tint text-six"
                : toast.kind === "error"
                ? "border-wicket-line bg-wicket-tint text-wicket"
                : "border-line bg-surface text-ink";

            return (
              <div
                key={toast.id}
                className={`flex items-center justify-between gap-3 rounded-lg border px-3.5 py-2.5 text-xs font-medium ${palette}`}
              >
                <span>{toast.message}</span>
                <button
                  type="button"
                  onClick={() =>
                    setToasts((prev) => prev.filter((t) => t.id !== toast.id))
                  }
                  aria-label="Dismiss notification"
                  className="opacity-75 hover:opacity-100"
                >
                  <X className="h-3.5 w-3.5" />
                </button>
              </div>
            );
          })}
        </div>
      )}

      <AuthModal
        open={authModalOpen}
        onClose={() => setAuthModalOpen(false)}
        onSuccess={handleAuthSuccess}
      />
    </div>
  );
}
