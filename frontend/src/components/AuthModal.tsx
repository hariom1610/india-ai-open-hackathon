"use client";

import { useEffect, useState } from "react";
import { AlertCircle, CheckCircle2, Loader2, X } from "lucide-react";
import { ApiError, api, setStoredAuth } from "@/lib/api";
import type { AuthResponse } from "@/lib/types";
import { TextMorph } from "./motion";

interface AuthModalProps {
  open: boolean;
  onClose: () => void;
  onSuccess: (auth: AuthResponse) => void;
}

export function AuthModal({ open, onClose, onSuccess }: AuthModalProps) {
  const [mode, setMode] = useState<"login" | "signup">("login");
  const [name, setName] = useState("");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [infoMessage, setInfoMessage] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);

  useEffect(() => {
    if (!open) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [open, onClose]);

  if (!open) return null;

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    setInfoMessage(null);

    if (mode === "signup" && name.trim().length < 2) {
      setError("Please enter your display name (at least 2 characters).");
      return;
    }
    if (!email.trim() || !password) {
      setError("Email and password are required.");
      return;
    }

    setSubmitting(true);
    try {
      const auth =
        mode === "login"
          ? await api.login({ email: email.trim(), password })
          : await api.signup({
              name: name.trim(),
              email: email.trim(),
              password,
            });
      if (auth.email_confirmation_required || !auth.token) {
        setPassword("");
        setInfoMessage(
          auth.message ||
            "Account created. Please check your email to confirm your account before signing in."
        );
        return;
      }
      setStoredAuth(auth);
      onSuccess(auth);
      setPassword("");
      onClose();
    } catch (err) {
      if (err instanceof ApiError) {
        setError(err.message);
      } else {
        setError("Unable to reach the server. Please try again.");
      }
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-overlay p-4"
      role="dialog"
      aria-modal="true"
      aria-labelledby="auth-modal-title"
      onClick={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
    >
      <div className="kb-surface dialog-fade-scale w-full max-w-md rounded-2xl p-5 sm:p-6">
        <div className="flex items-start justify-between gap-4">
          <div>
            <h2
              id="auth-modal-title"
              className="text-lg font-bold text-ink"
            >
              {mode === "login"
                ? "Sign in to Krikbuzz Live"
                : "Create your fan account"}
            </h2>
            <p className="mt-0.5 text-xs text-muted">
              {mode === "login"
                ? "Join predictions, fan chat, and track your leaderboard rank."
                : "Compete on over predictions and chat live with fans."}
            </p>
          </div>
          <button
            type="button"
            onClick={onClose}
            aria-label="Close sign in dialog"
            className="rounded-lg p-1.5 text-muted transition hover:bg-surface-subtle hover:text-ink"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        {/* Mode toggle */}
        <div className="mt-5 grid grid-cols-2 rounded-lg border border-line bg-surface-subtle p-1">
          <button
            type="button"
            onClick={() => {
              setMode("login");
              setError(null);
              setInfoMessage(null);
            }}
            className={`rounded-md py-1.5 text-xs font-semibold transition ${
              mode === "login"
                ? "bg-surface text-ink border border-line"
                : "text-muted hover:text-ink"
            }`}
          >
            Login
          </button>
          <button
            type="button"
            onClick={() => {
              setMode("signup");
              setError(null);
              setInfoMessage(null);
            }}
            className={`rounded-md py-1.5 text-xs font-semibold transition ${
              mode === "signup"
                ? "bg-surface text-ink border border-line"
                : "text-muted hover:text-ink"
            }`}
          >
            Sign Up
          </button>
        </div>

        {infoMessage && (
          <div
            role="status"
            className="mt-4 flex items-start gap-2 rounded-lg border border-primary-line bg-primary-tint px-3 py-2.5 text-xs text-primary"
          >
            <CheckCircle2 className="h-4 w-4 shrink-0 mt-0.5" aria-hidden="true" />
            <span>{infoMessage}</span>
          </div>
        )}

        {error && (
          <div
            role="alert"
            className="mt-4 flex items-start gap-2 rounded-lg border border-wicket-line bg-wicket-tint px-3 py-2.5 text-xs text-wicket"
          >
            <AlertCircle className="h-4 w-4 shrink-0 mt-0.5" aria-hidden="true" />
            <span>{error}</span>
          </div>
        )}

        <form onSubmit={handleSubmit} className="mt-4 space-y-3.5">
          {mode === "signup" && (
            <div>
              <label
                htmlFor="auth-name"
                className="mb-1 block text-xs font-medium text-ink"
              >
                Display Name
              </label>
              <input
                id="auth-name"
                type="text"
                autoComplete="name"
                value={name}
                onChange={(e) => setName(e.target.value)}
                placeholder="e.g. ViratFan99"
                required
                className="w-full rounded-lg border border-line bg-surface px-3 py-2.5 text-sm text-ink placeholder:text-muted focus:border-primary"
              />
            </div>
          )}

          <div>
            <label
              htmlFor="auth-email"
              className="mb-1 block text-xs font-medium text-ink"
            >
              Email
            </label>
            <input
              id="auth-email"
              type="email"
              autoComplete="email"
              value={email}
              onChange={(e) => setEmail(e.target.value)}
              placeholder="fan@krikbuzz.live"
              required
              className="w-full rounded-lg border border-line bg-surface px-3 py-2.5 text-sm text-ink placeholder:text-muted focus:border-primary"
            />
          </div>

          <div>
            <label
              htmlFor="auth-password"
              className="mb-1 block text-xs font-medium text-ink"
            >
              Password
            </label>
            <input
              id="auth-password"
              type="password"
              autoComplete={mode === "login" ? "current-password" : "new-password"}
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              placeholder="Enter password"
              required
              minLength={mode === "signup" ? 6 : 1}
              className="w-full rounded-lg border border-line bg-surface px-3 py-2.5 text-sm text-ink placeholder:text-muted focus:border-primary"
            />
          </div>

          <button
            type="submit"
            disabled={submitting}
            className="kb-btn-primary mt-2 inline-flex w-full items-center justify-center gap-2 rounded-lg px-4 py-2.5 text-sm font-semibold disabled:cursor-not-allowed disabled:opacity-60"
          >
            {submitting && <Loader2 className="h-4 w-4 animate-spin" />}
            <TextMorph>
              {mode === "login" ? "Sign In" : "Create Account"}
            </TextMorph>
          </button>
        </form>
      </div>
    </div>
  );
}
