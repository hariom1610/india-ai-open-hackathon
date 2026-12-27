export type ThemeId = "emerald" | "indigo" | "amber" | "rose";

export interface ThemeOption {
  id: ThemeId;
  name: string;
  swatch: string;
  accentHex: string;
}

export const THEMES: ThemeOption[] = [
  {
    id: "emerald",
    name: "Stadium Emerald",
    swatch: "from-emerald-400 via-teal-400 to-sky-500",
    accentHex: "#10b981",
  },
  {
    id: "indigo",
    name: "Royal Cyber",
    swatch: "from-violet-400 via-indigo-400 to-cyan-400",
    accentHex: "#818cf8",
  },
  {
    id: "amber",
    name: "Solar Dusk",
    swatch: "from-amber-400 via-orange-400 to-rose-400",
    accentHex: "#f59e0b",
  },
  {
    id: "rose",
    name: "Neon Crimson",
    swatch: "from-rose-400 via-fuchsia-400 to-cyan-300",
    accentHex: "#fb7185",
  },
];

const THEME_STORAGE_KEY = "krikbuzz_theme";

export function getStoredTheme(): ThemeId {
  if (typeof window === "undefined") return "emerald";
  try {
    const raw = window.localStorage.getItem(THEME_STORAGE_KEY) as ThemeId | null;
    if (raw && THEMES.some((t) => t.id === raw)) return raw;
  } catch {
    // Ignore storage errors
  }
  return "emerald";
}

export function applyTheme(theme: ThemeId): void {
  if (typeof document === "undefined") return;
  document.documentElement.setAttribute("data-theme", theme);
  try {
    window.localStorage.setItem(THEME_STORAGE_KEY, theme);
  } catch {
    // Ignore storage errors
  }
}
