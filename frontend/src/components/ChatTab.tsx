"use client";

import { useEffect, useRef, useState } from "react";
import { AlertTriangle, Loader2, Lock, MessageSquare, Send, ShieldAlert } from "lucide-react";
import { ApiError, api } from "@/lib/api";
import { formatRelativeTime } from "@/lib/ballFormat";
import type { ChatMessage, UserProfile } from "@/lib/types";
import { OnceTextEffect } from "./OnceTextEffect";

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
              ? "Rate limit reached — wait a few seconds before sending another message"
              : err.status === 422
              ? `Message blocked by moderation: ${err.message}`
              : err.message,
        });
      } else {
        setError({ message: "Unable to send message right now" });
      }
    } finally {
      setSending(false);
    }
  };

  return (
    <div className="grid grid-cols-1 gap-5 lg:grid-cols-12">
      <section className="kb-surface flex h-[520px] flex-col overflow-hidden rounded-2xl sm:h-[580px] lg:col-span-8">
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-line px-5 py-3.5">
          <div className="flex items-center gap-2">
            <MessageSquare className="h-4 w-4 text-primary" strokeWidth={1.5} aria-hidden="true" />
            <h2 className="text-sm font-semibold text-ink">Fan chat</h2>
          </div>
          <span className="text-xs text-muted tabular-nums">
            {messages.length} {messages.length === 1 ? "message" : "messages"}
          </span>
        </div>

        <div
          className="flex-1 space-y-2.5 overflow-y-auto bg-canvas px-4 py-3.5"
          aria-live="polite"
          aria-label="Fan chat messages"
        >
          {messages.length === 0 ? (
            <div className="flex h-full flex-col items-center justify-center px-4 text-center">
              <MessageSquare className="h-6 w-6 text-muted" strokeWidth={1.5} aria-hidden="true" />
              <OnceTextEffect
                as="p"
                onceKey="chat-empty-title"
                className="mt-2.5 text-sm font-semibold text-ink"
              >
                Start the conversation
              </OnceTextEffect>
              <p className="mt-1 text-xs text-muted">
                Abusive or spam messages are held automatically.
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
                    className={`max-w-[85%] rounded-2xl border px-3.5 py-2.5 text-sm ${
                      isMine
                        ? "border-primary-line bg-primary-tint text-ink"
                        : "border-line bg-surface text-ink"
                    }`}
                  >
                    <div className="mb-0.5 flex items-center gap-2 text-[11px]">
                      <span
                        className={`font-medium ${
                          isMine ? "text-primary" : "text-four"
                        }`}
                      >
                        {msg.user_name}
                      </span>
                      <span className="text-muted tabular-nums">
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

        {error && (
          <div
            role="alert"
            className={`mx-3.5 my-2 flex items-start gap-2 rounded-xl border px-3 py-2 text-xs ${
              error.status === 429
                ? "border-six-line bg-six-tint text-six"
                : "border-wicket-line bg-wicket-tint text-wicket"
            }`}
          >
            {error.status === 429 ? (
              <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" strokeWidth={1.5} aria-hidden="true" />
            ) : (
              <ShieldAlert className="mt-0.5 h-4 w-4 shrink-0" strokeWidth={1.5} aria-hidden="true" />
            )}
            <span className="flex-1">{error.message}</span>
            <button
              type="button"
              onClick={() => setError(null)}
              className="text-[11px] font-medium underline"
            >
              Dismiss
            </button>
          </div>
        )}

        <div className="border-t border-line bg-surface p-3.5">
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
                placeholder="Write a message"
                className="h-10 flex-1 rounded-xl border border-line bg-surface px-3.5 text-sm text-ink placeholder:text-muted focus:border-primary"
              />
              <button
                type="submit"
                disabled={sending || !text.trim()}
                aria-label="Send message"
                className="kb-btn-primary inline-flex h-10 w-10 shrink-0 items-center justify-center rounded-xl disabled:opacity-50"
              >
                {sending ? (
                  <Loader2 className="h-4 w-4 animate-spin" />
                ) : (
                  <Send className="h-4 w-4" strokeWidth={1.5} />
                )}
              </button>
            </form>
          ) : (
            <button
              type="button"
              onClick={onRequireAuth}
              className="inline-flex h-10 w-full items-center justify-center gap-2 rounded-xl border border-primary-line bg-primary-tint text-xs font-medium text-primary transition-colors duration-150 hover:bg-surface-subtle"
            >
              <Lock className="h-3.5 w-3.5" strokeWidth={1.5} aria-hidden="true" />
              Sign in to join the chat
            </button>
          )}
        </div>
      </section>

      <aside className="hidden lg:col-span-4 lg:block">
        <div className="kb-surface space-y-3 rounded-2xl p-5">
          <h3 className="text-sm font-semibold text-ink">Chat guidelines</h3>
          <ul className="space-y-2 text-xs leading-relaxed text-muted">
            <li>Messages are screened automatically before appearing.</li>
            <li>Up to 5 messages per 10 seconds per fan account.</li>
            <li>Keep discussion respectful and focused on the match.</li>
          </ul>
          <div className="border-t border-line pt-3 text-xs text-muted">
            Match ID:{" "}
            <code className="rounded-md border border-line bg-surface-subtle px-1.5 py-0.5 text-[11px] text-ink">
              {matchId}
            </code>
          </div>
        </div>
      </aside>
    </div>
  );
}
