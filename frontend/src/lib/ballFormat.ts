import type { Ball } from "./types";

export interface BallBadgeStyle {
  label: string;
  className: string;
  ariaLabel: string;
}

export function getBallBadge(ball: Ball): BallBadgeStyle {
  if (ball.is_wicket) {
    return {
      label: "W",
      className:
        "bg-rose-500 text-white border border-rose-400/70 shadow-sm shadow-rose-950/60",
      ariaLabel: `Wicket${ball.wicket_type ? `, ${ball.wicket_type}` : ""}`,
    };
  }

  if (ball.extra_type === "wide") {
    const total = ball.extras + ball.runs;
    return {
      label: total > 1 ? `${total}wd` : "wd",
      className:
        "bg-amber-500/20 text-amber-300 border border-amber-400/40",
      ariaLabel: `${total} wide`,
    };
  }

  if (ball.extra_type === "noball") {
    const total = ball.extras + ball.runs;
    return {
      label: total > 1 ? `${total}nb` : "nb",
      className:
        "bg-amber-500/20 text-amber-300 border border-amber-400/40",
      ariaLabel: `${total} no ball`,
    };
  }

  if (ball.runs === 6) {
    return {
      label: "6",
      className:
        "bg-emerald-500 text-slate-950 border border-emerald-300/80 shadow-sm shadow-emerald-950/60",
      ariaLabel: "Six runs",
    };
  }

  if (ball.runs === 4) {
    return {
      label: "4",
      className:
        "bg-sky-500 text-slate-950 border border-sky-300/80 shadow-sm shadow-sky-950/60",
      ariaLabel: "Four runs",
    };
  }

  if (ball.extra_type === "bye" || ball.extra_type === "legbye") {
    const prefix = ball.extra_type === "bye" ? "b" : "lb";
    return {
      label: `${ball.extras}${prefix}`,
      className:
        "bg-slate-700/80 text-slate-200 border border-slate-600/60",
      ariaLabel: `${ball.extras} ${ball.extra_type}`,
    };
  }

  if (ball.runs === 0 && ball.extras === 0) {
    return {
      label: "•",
      className:
        "bg-slate-800 text-slate-400 border border-slate-700",
      ariaLabel: "Dot ball",
    };
  }

  return {
    label: String(ball.runs + ball.extras),
    className:
      "bg-slate-700/90 text-slate-100 border border-slate-600/80",
    ariaLabel: `${ball.runs + ball.extras} runs`,
  };
}

export function formatOverBall(ball: Ball): string {
  return `${ball.over_num}.${ball.ball_in_over}`;
}

export function formatRelativeTime(iso?: string | null): string {
  if (!iso) return "";
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return "";
  return date.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
}
