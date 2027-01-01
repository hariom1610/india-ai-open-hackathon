"use client";

import { useEffect, useState } from "react";
import { TextEffect } from "@/components/motion-primitives/text-effect";

const playedOnceKeys = new Set<string>();

/**
 * Plays Motion-Primitives TextEffect once per browser visit for a given key.
 * Re-renders and tab switches render plain static text immediately.
 */
export function OnceTextEffect({
  children,
  onceKey,
  as = "span",
  className,
}: {
  children: string;
  onceKey: string;
  as?: "span" | "h1" | "h2" | "h3" | "p";
  className?: string;
}) {
  const [shouldAnimate] = useState(() => !playedOnceKeys.has(onceKey));

  useEffect(() => {
    playedOnceKeys.add(onceKey);
  }, [onceKey]);

  const Tag = as;

  if (!shouldAnimate) {
    return <Tag className={className}>{children}</Tag>;
  }

  return (
    <TextEffect
      as={as}
      per="word"
      preset="fade"
      className={className}
      segmentTransition={{ duration: 0.22, ease: [0.22, 1, 0.36, 1] }}
      containerTransition={{ staggerChildren: 0.04 }}
    >
      {children}
    </TextEffect>
  );
}
