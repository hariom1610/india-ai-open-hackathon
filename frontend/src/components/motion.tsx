"use client";

import { useEffect, useRef, useState } from "react";

/** Track which TextEffect keys have already played in this browser visit. */
const playedTextEffectKeys = new Set<string>();

function prefersReducedMotion(): boolean {
  if (typeof window === "undefined") return false;
  return window.matchMedia("(prefers-reduced-motion: reduce)").matches;
}

/**
 * Subtle fade-up by word that plays once per visit for a given `onceKey`.
 * Re-renders, tab switches, or live data updates will not replay the animation.
 */
export function TextEffect({
  children,
  onceKey,
  className = "",
  as: Tag = "span",
}: {
  children: string;
  onceKey: string;
  className?: string;
  as?: "span" | "h1" | "h2" | "h3" | "p";
}) {
  const [shouldAnimate] = useState(() => {
    if (playedTextEffectKeys.has(onceKey)) return false;
    return true;
  });

  useEffect(() => {
    playedTextEffectKeys.add(onceKey);
  }, [onceKey]);

  const words = children.split(" ");

  if (!shouldAnimate) {
    return <Tag className={className}>{children}</Tag>;
  }

  return (
    <Tag className={className}>
      {words.map((word, idx) => (
        <span
          key={`${idx}-${word}`}
          className="word-fade-up inline-block"
          style={{ animationDelay: `${Math.min(idx * 45, 280)}ms` }}
        >
          {word}
          {idx < words.length - 1 ? "\u00A0" : ""}
        </span>
      ))}
    </Tag>
  );
}

/**
 * Sliding / animated numeric display for scoreboard & leaderboard values.
 */
export function AnimatedNumber({
  value,
  decimals = 0,
  className = "",
}: {
  value: number;
  decimals?: number;
  className?: string;
}) {
  const [displayKey, setDisplayKey] = useState(0);
  const [direction, setDirection] = useState<"up" | "down" | null>(null);
  const prevRef = useRef<number>(value);

  useEffect(() => {
    if (prevRef.current === value) return;
    if (!prefersReducedMotion()) {
      setDirection(value > prevRef.current ? "up" : "down");
      setDisplayKey((k) => k + 1);
    }
    prevRef.current = value;
  }, [value]);

  const formatted = decimals > 0 ? value.toFixed(decimals) : String(value);
  const animClass =
    direction === "up"
      ? "num-slide-up"
      : direction === "down"
      ? "num-slide-down"
      : "";

  return (
    <span className={`inline-block overflow-hidden align-bottom tabular-nums ${className}`}>
      <span key={displayKey} className={`inline-block ${animClass}`}>
        {formatted}
      </span>
    </span>
  );
}

/**
 * Smooth text morph for button labels and short status transitions
 * (e.g. "Lock Prediction" -> "Locked").
 */
export function TextMorph({
  children,
  className = "",
}: {
  children: string;
  className?: string;
}) {
  const [shown, setShown] = useState(children);
  const [morphKey, setMorphKey] = useState(0);

  useEffect(() => {
    if (children === shown) return;
    setShown(children);
    setMorphKey((k) => k + 1);
  }, [children, shown]);

  return (
    <span key={morphKey} className={`text-morph-in inline-block ${className}`}>
      {shown}
    </span>
  );
}

/**
 * Short, calm fade/slide transition wrapper between tab panels.
 */
export function TransitionPanel({
  activeKey,
  children,
  className = "",
}: {
  activeKey: string;
  children: React.ReactNode;
  className?: string;
}) {
  return (
    <div key={activeKey} className={`transition-panel-in ${className}`}>
      {children}
    </div>
  );
}
