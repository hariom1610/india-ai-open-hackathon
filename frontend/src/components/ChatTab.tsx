"use client";

import { useEffect, useRef, useState } from "react";
import { AlertTriangle, Loader2, Lock, MessageSquare, Send, ShieldAlert } from "lucide-react";
import { ApiError, api } from "@/lib/api";
import { formatRelativeTime } from "@/lib/ballFormat";
import type { ChatMessage, UserProfile } from "@/lib/types";
import { TextEffect } from "./motion";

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
    <section className="kb-surface flex flex-col rounded-xl overflow-hidden h-[500px] sm:h-[560px]">
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-line px-4 py-3">
        <div className="flex items-center gap-2">
          <MessageSquare className="h-4 w-4 text-primary" aria-hidden="true" />
          <h2 className="text-sm font-bold text-ink">
            <TextEffect onceKey="chat-heading">Live Fan Chat</TextEffect>
          </h2>
        </div>
        <span className="text-[11px] text-muted">
          Moderated · Rate-limited
        </span>
      </div>

      {/* Messages area */}
      <div
        className="flex-1 overflow-y-auto px-4 py-3 space-y-2.5 bg-canvas"
        aria-live="polite"
        aria-label="Fan chat messages"
      >
        {messages.length === 0 ? (
          <div className="flex h-full flex-col items-center justify-center text-center px-4">
            <MessageSquare className="h-7 w-7 text-muted" aria-hidden="true" />
            <TextEffect
              as="p"
              onceKey="chat-empty-title"
              className="mt-2 text-sm font-semibold text-ink"
            >
              Start the conversation
            </TextEffect>
            <p className="mt-1 text-xs text-muted">
              Be respectful — abusive or spam messages are held automatically.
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
                  className={`max-w-[85%] rounded-xl border px-3.5 py-2 text-sm ${
                    isMine
                      ? "bg-primary-tint border-primary-line text-ink"
                      : "bg-surface border-line text-ink"
                  }`}
                >
                  <div className="mb-0.5 flex items-center gap-2 text-[11px]">
                    <span
                      className={`font-semibold ${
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

      {/* Inline error banner */}
      {error && (
        <div
          role="alert"
          className={`mx-3 my-2 flex items-start gap-2 rounded-lg border px-3 py-2 text-xs ${
            error.status === 429
              ? "border-six-line bg-six-tint text-six"
              : "border-wicket-line bg-wicket-tint text-wicket"
          }`}
        >
          {error.status === 429 ? (
            <AlertTriangle className="h-4 w-4 shrink-0 mt-0.5" aria-hidden="true" />
          ) : (
            <ShieldAlert className="h-4 w-4 shrink-0 mt-0.5" aria-hidden="true" />
          )}
          <span className="flex-1">{error.message}</span>
          <button
            type="button"
            onClick={() => setError(null)}
            className="text-[11px] font-semibold underline"
          >
            Dismiss
          </button>
        </div>
      )}

      {/* Composer */}
      <div className="border-t border-line bg-surface p-3">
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
              className="flex-1 rounded-lg border border-line bg-surface px-3.5 py-2.5 text-sm text-ink placeholder:text-muted focus:border-primary"
            />
            <button
              type="submit"
              disabled={sending || !text.trim()}
              aria-label="Send message"
              className="kb-btn-primary inline-flex h-10 w-10 shrink-0 items-center justify-center rounded-lg disabled:opacity-50"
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
            className="inline-flex w-full items-center justify-center gap-2 rounded-lg border border-primary-line bg-primary-tint py-2.5 text-xs font-semibold text-primary transition hover:bg-surface-subtle"
          >
            <Lock className="h-3.5 w-3.5" aria-hidden="true" />
            Sign in to join the live fan chat
          </button>
        )}
      </div>
    </section>
  );
}
