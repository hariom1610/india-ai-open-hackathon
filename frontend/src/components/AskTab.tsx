"use client";

import { useEffect, useRef, useState } from "react";
import {
  AlertCircle,
  Loader2,
  Mic,
  MicOff,
  Send,
  ShieldCheck,
  Sparkles,
  Volume2,
  VolumeX,
} from "lucide-react";
import { ApiError, api } from "@/lib/api";

interface QaEntry {
  id: string;
  question: string;
  answer: string;
  grounded: boolean;
  modelTier?: string | null;
}

interface AskTabProps {
  matchId: string;
}

interface SpeechRecognitionResultLike {
  0: { transcript: string };
}

interface SpeechRecognitionEventLike {
  results: { [index: number]: SpeechRecognitionResultLike };
}

interface SpeechRecognitionLike {
  lang: string;
  interimResults: boolean;
  maxAlternatives: number;
  start: () => void;
  stop: () => void;
  onresult: ((event: SpeechRecognitionEventLike) => void) | null;
  onerror: (() => void) | null;
  onend: (() => void) | null;
}

type SpeechRecognitionCtor = new () => SpeechRecognitionLike;

function getSpeechRecognitionCtor(): SpeechRecognitionCtor | null {
  if (typeof window === "undefined") return null;
  const win = window as unknown as Record<string, unknown>;
  return (win.SpeechRecognition || win.webkitSpeechRecognition || null) as SpeechRecognitionCtor | null;
}

const SUGGESTED_PROMPTS = [
  "What is the current score and run rate?",
  "Who is batting and bowling right now?",
  "How many wickets have fallen so far?",
  "Summarize the last few deliveries.",
];

export function AskTab({ matchId }: AskTabProps) {
  const [question, setQuestion] = useState("");
  const [history, setHistory] = useState<QaEntry[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  // Bonus 2: Voice Ask the Match
  const [speechSupported, setSpeechSupported] = useState(false);
  const [listening, setListening] = useState(false);
  const [speakAloud, setSpeakAloud] = useState(false);
  const [ttsSupported, setTtsSupported] = useState(false);
  const recognitionRef = useRef<SpeechRecognitionLike | null>(null);

  useEffect(() => {
    setSpeechSupported(Boolean(getSpeechRecognitionCtor()));
    setTtsSupported(typeof window !== "undefined" && "speechSynthesis" in window);
    return () => {
      try {
        recognitionRef.current?.stop();
      } catch {
        // Ignore stop errors
      }
      if (typeof window !== "undefined" && "speechSynthesis" in window) {
        window.speechSynthesis.cancel();
      }
    };
  }, []);

  const readTextAloud = (text: string) => {
    if (!speakAloud || !ttsSupported) return;
    try {
      window.speechSynthesis.cancel();
      const utterance = new SpeechSynthesisUtterance(text);
      utterance.rate = 1.02;
      window.speechSynthesis.speak(utterance);
    } catch {
      // Ignore synthesis errors
    }
  };

  const askQuestion = async (rawQuestion: string) => {
    const trimmed = rawQuestion.trim();
    if (!trimmed) return;

    setError(null);
    setLoading(true);
    try {
      const res = await api.askMatch(matchId, { question: trimmed });
      const entry: QaEntry = {
        id: `${Date.now()}-${Math.random().toString(36).slice(2, 7)}`,
        question: trimmed,
        answer: res.answer,
        grounded: res.grounded,
        modelTier: res.model_tier,
      };
      setHistory((prev) => [entry, ...prev]);
      setQuestion("");
      readTextAloud(res.answer);
    } catch (err) {
      if (err instanceof ApiError) {
        setError(err.message);
      } else {
        setError("Could not answer right now. Please check your connection.");
      }
    } finally {
      setLoading(false);
    }
  };

  const handleSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    void askQuestion(question);
  };

  const toggleVoiceInput = () => {
    setError(null);
    if (listening) {
      try {
        recognitionRef.current?.stop();
      } catch {
        // Ignore
      }
      setListening(false);
      return;
    }

    const Ctor = getSpeechRecognitionCtor();
    if (!Ctor) {
      setError("Voice input is not supported in this browser.");
      return;
    }

    try {
      const recognition = new Ctor();
      recognition.lang = "en-IN";
      recognition.interimResults = false;
      recognition.maxAlternatives = 1;
      recognition.onresult = (event) => {
        const transcript = event.results?.[0]?.[0]?.transcript?.trim();
        if (transcript) {
          setQuestion(transcript);
          void askQuestion(transcript);
        }
      };
      recognition.onerror = () => {
        setListening(false);
        setError("Could not capture voice input. Please try typing instead.");
      };
      recognition.onend = () => {
        setListening(false);
      };
      recognitionRef.current = recognition;
      setListening(true);
      recognition.start();
    } catch {
      setListening(false);
      setError("Unable to start microphone. Check microphone permissions.");
    }
  };

  return (
    <section className="space-y-4 animate-fade-up-3d">
      <div className="glass-panel rounded-3xl p-4 sm:p-5">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div>
            <h2 className="flex items-center gap-2 text-base font-bold text-white">
              <Sparkles className="h-4 w-4 text-emerald-400" aria-hidden="true" />
              Ask the Match
            </h2>
            <p className="text-xs text-slate-400">
              Grounded strictly in live match data — ask by text or voice.
            </p>
          </div>

          {ttsSupported && (
            <button
              type="button"
              onClick={() => {
                const next = !speakAloud;
                setSpeakAloud(next);
                if (!next) window.speechSynthesis.cancel();
              }}
              aria-pressed={speakAloud}
              className={`inline-flex items-center gap-1.5 rounded-lg border px-2.5 py-1.5 text-xs font-medium transition ${
                speakAloud
                  ? "border-emerald-500/50 bg-emerald-500/15 text-emerald-300"
                  : "border-slate-700 bg-slate-950 text-slate-300 hover:border-slate-600"
              }`}
            >
              {speakAloud ? (
                <Volume2 className="h-3.5 w-3.5" aria-hidden="true" />
              ) : (
                <VolumeX className="h-3.5 w-3.5" aria-hidden="true" />
              )}
              <span>{speakAloud ? "Read Aloud On" : "Read Aloud"}</span>
            </button>
          )}
        </div>

        {/* Suggested prompts */}
        <div className="mt-3 flex flex-wrap gap-2">
          {SUGGESTED_PROMPTS.map((prompt) => (
            <button
              key={prompt}
              type="button"
              disabled={loading}
              onClick={() => void askQuestion(prompt)}
              className="rounded-full border border-slate-700/80 bg-slate-950 px-3 py-1 text-[11px] font-medium text-slate-300 transition hover:border-emerald-500/50 hover:text-emerald-200 disabled:opacity-50"
            >
              {prompt}
            </button>
          ))}
        </div>

        {/* Input form with Bonus 2 Mic button */}
        <form onSubmit={handleSubmit} className="mt-4 flex items-center gap-2">
          <label htmlFor="ask-input" className="sr-only">
            Ask a question about the match
          </label>
          <input
            id="ask-input"
            type="text"
            value={question}
            onChange={(e) => setQuestion(e.target.value)}
            placeholder={
              listening
                ? "Listening... speak your question"
                : "Ask about score, batters, overs, or wickets..."
            }
            className="flex-1 rounded-xl border border-slate-700 bg-slate-950 px-3.5 py-2.5 text-sm text-white placeholder:text-slate-500 focus:border-emerald-500 focus:outline-none focus:ring-2 focus:ring-emerald-500/30"
          />

          <button
            type="button"
            onClick={toggleVoiceInput}
            disabled={!speechSupported || loading}
            aria-label={listening ? "Stop voice input" : "Ask with voice"}
            title={
              speechSupported
                ? listening
                  ? "Listening — click to stop"
                  : "Ask with your voice"
                : "Voice input unsupported in this browser"
            }
            className={`inline-flex h-10 w-10 shrink-0 items-center justify-center rounded-xl border transition focus:outline-none focus:ring-2 focus:ring-emerald-400/60 ${
              listening
                ? "border-rose-400 bg-rose-500/20 text-rose-300 animate-pulse"
                : speechSupported
                ? "border-slate-700 bg-slate-950 text-slate-200 hover:border-emerald-500/50 hover:text-emerald-300"
                : "border-slate-800 bg-slate-950 text-slate-600 cursor-not-allowed"
            }`}
          >
            {listening ? <MicOff className="h-4 w-4" /> : <Mic className="h-4 w-4" />}
          </button>

          <button
            type="submit"
            disabled={loading || !question.trim()}
            aria-label="Ask question"
            className="accent-btn inline-flex h-10 w-10 shrink-0 items-center justify-center rounded-xl disabled:opacity-50 focus:outline-none focus:ring-2 focus:ring-white/40"
          >
            {loading ? (
              <Loader2 className="h-4 w-4 animate-spin" />
            ) : (
              <Send className="h-4 w-4" />
            )}
          </button>
        </form>

        {!speechSupported && (
          <p className="mt-2 text-[11px] text-slate-500">
            Voice input uses the Web Speech API (available in Chrome/Edge/Safari).
          </p>
        )}

        {error && (
          <div
            role="alert"
            className="mt-3 flex items-start gap-2 rounded-xl border border-rose-500/40 bg-rose-500/10 px-3 py-2 text-xs text-rose-200"
          >
            <AlertCircle className="h-4 w-4 shrink-0 text-rose-400 mt-0.5" />
            <span>{error}</span>
          </div>
        )}
      </div>

      {/* Q&A Answers */}
      {history.length === 0 ? (
        <div className="flex flex-col items-center justify-center rounded-2xl border border-dashed border-slate-700/80 bg-slate-900/50 px-6 py-10 text-center">
          <Sparkles className="h-7 w-7 text-slate-500" aria-hidden="true" />
          <p className="mt-2 text-sm font-semibold text-slate-200">
            Ask anything about the live game
          </p>
          <p className="mt-1 text-xs text-slate-400">
            Answers are grounded in verified ball-by-ball records with zero hallucinated stats.
          </p>
        </div>
      ) : (
        <div className="space-y-3" aria-live="polite">
          {history.map((item) => (
            <article
              key={item.id}
              className="glass-panel animate-fade-up-3d rounded-2xl p-4"
            >
              <p className="text-xs font-semibold text-sky-300">
                Q: {item.question}
              </p>
              <p className="mt-2 text-sm leading-relaxed text-slate-100">
                {item.answer}
              </p>
              <div className="mt-3 flex flex-wrap items-center gap-2">
                <span
                  className={`inline-flex items-center gap-1 rounded-full border px-2 py-0.5 text-[10px] font-semibold uppercase tracking-wider ${
                    item.grounded
                      ? "border-emerald-500/40 bg-emerald-500/15 text-emerald-300"
                      : "border-amber-500/40 bg-amber-500/15 text-amber-300"
                  }`}
                >
                  <ShieldCheck className="h-3 w-3" aria-hidden="true" />
                  {item.grounded ? "Grounded in Match Data" : "Limited Context"}
                </span>
                {item.modelTier && (
                  <span className="rounded-full border border-slate-700 bg-slate-950 px-2 py-0.5 text-[10px] font-medium text-slate-400">
                    {item.modelTier}
                  </span>
                )}
              </div>
            </article>
          ))}
        </div>
      )}
    </section>
  );
}
