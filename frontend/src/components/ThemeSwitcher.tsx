"use client";

import { useEffect, useRef, useState } from "react";
import { Palette } from "lucide-react";
import { THEMES, applyTheme, getStoredTheme, type ThemeId } from "@/lib/themes";

export function ThemeSwitcher() {
  const [theme, setTheme] = useState<ThemeId>("emerald");
  const [open, setOpen] = useState(false);
  const containerRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    const initial = getStoredTheme();
    setTheme(initial);
    applyTheme(initial);
  }, []);

  useEffect(() => {
    if (!open) return;
    const onDocClick = (e: MouseEvent) => {
      if (!containerRef.current?.contains(e.target as Node)) {
        setOpen(false);
      }
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") setOpen(false);
    };
    document.addEventListener("mousedown", onDocClick);
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("mousedown", onDocClick);
      document.removeEventListener("keydown", onKey);
    };
  }, [open]);

  const selectTheme = (next: ThemeId) => {
    setTheme(next);
    applyTheme(next);
    setOpen(false);
  };

  const active = THEMES.find((t) => t.id === theme) ?? THEMES[0];

  return (
    <div className="relative" ref={containerRef}>
      <button
        type="button"
        onClick={() => setOpen((prev) => !prev)}
        aria-expanded={open}
        aria-label="Switch color theme"
        title={`Theme: ${active.name}`}
        className="glass-subcard inline-flex items-center gap-1.5 rounded-lg px-2.5 py-1.5 text-xs font-medium text-slate-200 hover:text-white focus:outline-none focus:ring-2 focus:ring-white/30"
      >
        <span
          className={`h-3 w-3 rounded-full bg-gradient-to-tr ${active.swatch} shadow-sm ring-1 ring-white/40`}
        />
        <Palette className="h-3.5 w-3.5 opacity-85" aria-hidden="true" />
        <span className="hidden md:inline">Theme</span>
      </button>

      {open && (
        <div
          role="menu"
          aria-label="Select visual theme"
          className="glass-panel animate-fade-up-3d absolute right-0 mt-2 w-48 rounded-2xl p-2 z-50"
        >
          <p className="px-2.5 py-1 text-[10px] font-bold uppercase tracking-widest text-slate-400">
            Glass Theme
          </p>
          <div className="mt-1 space-y-1">
            {THEMES.map((option) => {
              const isSelected = option.id === theme;
              return (
                <button
                  key={option.id}
                  type="button"
                  role="menuitemradio"
                  aria-checked={isSelected}
                  onClick={() => selectTheme(option.id)}
                  className={`flex w-full items-center gap-2.5 rounded-xl px-2.5 py-2 text-left text-xs font-medium transition ${
                    isSelected
                      ? "bg-white/15 text-white ring-1 ring-white/25"
                      : "text-slate-300 hover:bg-white/8 hover:text-white"
                  }`}
                >
                  <span
                    className={`h-4 w-4 rounded-full bg-gradient-to-tr ${option.swatch} shadow-md ring-1 ring-white/40 shrink-0`}
                  />
                  <span className="flex-1 truncate">{option.name}</span>
                  {isSelected && (
                    <span className="h-1.5 w-1.5 rounded-full bg-white shadow" />
                  )}
                </button>
              );
            })}
          </div>
        </div>
      )}
    </div>
  );
}
