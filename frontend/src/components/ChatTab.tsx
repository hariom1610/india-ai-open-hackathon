"use client";

import { useEffect, useRef, useState } from "react";
import { AlertTriangle, Loader2, Lock, MessageSquare, Send, ShieldAlert } from "lucide-react";
import { ApiError, api } from "@/lib/api";
import { formatRelativeTime } from "@/lib/ballFormat";
import type { ChatMessage, UserProfile } from "@/lib/types";

interface ChatTabProps {
  matchId: string;
  messages: ChatMessage[];
  user: UserProfile | null;
  onRequireAuth: () => void;
  onMessageSent: (msg: ChatMessage) => void;
}

export function ChatTab({
  matchId,
  messages,
  user,
  onRequireAuth,
  onMessageSent,
}: ChatTabProps) {
  const [text, setText] = useState("");
  const [sending, setSending] = useState(false);
  const [error, setError] = useState<{ status?: number; message: string } | null>(null);
  const endRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    endRef.current?.scrollIntoView({ behavior: "smooth", block: "nearest" });
  }, [messages.length]);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);

    if (!user) {
      onRequireAuth();
      return;
    }

    const trimmed = text.trim();
    if (!trimmed) return;

    setSending(true);
    try {
      const msg = await api.sendChat(matchId, { text: trimmed });
      onMessageSent(msg);
      setText("");
    } catch (err) {
      if (err instanceof ApiError) {
        if (err.status === 401) {
          onRequireAuth();
        }
        setError({
          status: err.status,
          message:
            err.status === 429
              ? "Rate limit reached — please wait a few seconds before sending another message."
              : err.status === 422
              ? `Message blocked by moderation: ${err.message}`
              : err.message,
        });
      } else {
        setError({ message: "Unable to send message right now." });
      }
    } finally {
      setSending(false);
    }
  };

  return (
    <section className="glass-panel animate-fade-up-3d flex flex-col rounded-3xl overflow-hidden h-[520px] sm:h-[580px]">
      <div className="flex items-center justify-between border-b border-white/10 px-4 py-3">
        <div className="flex items-center gap-2">
          <MessageSquare className="h-4 w-4 text-emerald-400" aria-hidden="true" />
          <h2 className="text-sm font-bold text-white">Live Fan Chat</h2>
        </div>
        <span className="text-[11px] text-slate-400">
          AI-moderated • Rate-limited
        </span>
      </div>

      {/* Messages area */}
      <div
        className="flex-1 overflow-y-auto px-4 py-3 space-y-2.5"
        aria-live="polite"
        aria-label="Fan chat messages"
      >
        {messages.length === 0 ? (
          <div className="flex h-full flex-col items-center justify-center text-center px-4">
            <MessageSquare className="h-8 w-8 text-slate-600" aria-hidden="true" />
            <p className="mt-2 text-sm font-semibold text-slate-300">
              Start the stadium roar
            </p>
            <p className="mt-1 text-xs text-slate-500">
              Be respectful — toxic or spammy messages are filtered automatically.
            </p>
          </div>
        ) : (
          messages.map((msg) => {
            const isMine = user && msg.user_id === user.id;
            return (
              <div
                key={msg.id}
                className={`flex flex-col ${isMine ? "items-end" : "items-start"}`}
              >
                <div
                  className={`max-w-[85%] rounded-2xl px-3.5 py-2 text-sm ${
                    isMine
                      ? "bg-emerald-500/20 border border-emerald-500/35 text-emerald-50"
                      : "bg-slate-800/90 border border-slate-700/70 text-slate-100"
                  }`}
                >
                  <div className="mb-0.5 flex items-center gap-2 text-[11px]">
                    <span
                      className={`font-semibold ${
                        isMine ? "text-emerald-300" : "text-sky-300"
                      }`}
                    >
                      {msg.user_name}
                    </span>
                    <span className="text-slate-500 tabular-nums">
                      {formatRelativeTime(msg.created_at)}
                    </span>
                  </div>
                  <p className="break-words leading-relaxed">{msg.text}</p>
                </div>
              </div>
            );
          })
        )}
        <div ref={endRef} />
      </div>

      {/* Inline error toast/banner for 429 / 422 */}
      {error && (
        <div
          role="alert"
          className={`mx-3 mb-2 flex items-start gap-2 rounded-xl border px-3 py-2 text-xs ${
            error.status === 429
              ? "border-amber-500/40 bg-amber-500/15 text-amber-200"
              : "border-rose-500/40 bg-rose-500/15 text-rose-200"
          }`}
        >
          {error.status === 429 ? (
            <AlertTriangle className="h-4 w-4 shrink-0 text-amber-400 mt-0.5" />
          ) : (
            <ShieldAlert className="h-4 w-4 shrink-0 text-rose-400 mt-0.5" />
          )}
          <span className="flex-1">{error.message}</span>
          <button
            type="button"
            onClick={() => setError(null)}
            className="text-[11px] font-semibold underline opacity-80 hover:opacity-100"
          >
            Dismiss
          </button>
        </div>
      )}

      {/* Composer */}
      <div className="border-t border-white/10 bg-black/25 p-3">
        {user ? (
          <form onSubmit={handleSubmit} className="flex items-center gap-2">
            <label htmlFor="chat-input" className="sr-only">
              Chat message
            </label>
            <input
              id="chat-input"
              type="text"
              maxLength={300}
              value={text}
              onChange={(e) => setText(e.target.value)}
              placeholder="React to the latest ball..."
              className="flex-1 rounded-xl border border-slate-700 bg-slate-900 px-3.5 py-2.5 text-sm text-white placeholder:text-slate-500 focus:border-emerald-500 focus:outline-none focus:ring-2 focus:ring-emerald-500/30"
            />
            <button
              type="submit"
              disabled={sending || !text.trim()}
              aria-label="Send message"
              className="accent-btn inline-flex h-10 w-10 shrink-0 items-center justify-center rounded-xl disabled:opacity-50 focus:outline-none focus:ring-2 focus:ring-white/40"
            >
              {sending ? (
                <Loader2 className="h-4 w-4 animate-spin" />
              ) : (
                <Send className="h-4 w-4" />
              )}
            </button>
          </form>
        ) : (
          <button
            type="button"
            onClick={onRequireAuth}
            className="inline-flex w-full items-center justify-center gap-2 rounded-xl border border-emerald-500/40 bg-emerald-500/10 py-2.5 text-xs font-semibold text-emerald-300 transition hover:bg-emerald-500/20"
          >
            <Lock className="h-3.5 w-3.5" />
            Sign in to join the live fan chat
          </button>
        )}
      </div>
    </section>
  );
}
