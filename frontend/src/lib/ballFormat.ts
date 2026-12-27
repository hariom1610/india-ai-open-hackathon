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
      className: "bg-wicket text-on-accent border border-wicket",
      ariaLabel: `Wicket${ball.wicket_type ? `, ${ball.wicket_type}` : ""}`,
    };
  }

  if (ball.extra_type === "wide") {
    const total = ball.extras + ball.runs;
    return {
      label: total > 1 ? `${total}wd` : "wd",
      className: "bg-six-tint text-six border border-six-line",
      ariaLabel: `${total} wide`,
    };
  }

  if (ball.extra_type === "noball") {
    const total = ball.extras + ball.runs;
    return {
      label: total > 1 ? `${total}nb` : "nb",
      className: "bg-six-tint text-six border border-six-line",
      ariaLabel: `${total} no ball`,
    };
  }

  if (ball.runs === 6) {
    return {
      label: "6",
      className: "bg-six text-on-accent border border-six",
      ariaLabel: "Six runs",
    };
  }

  if (ball.runs === 4) {
    return {
      label: "4",
      className: "bg-four text-on-accent border border-four",
      ariaLabel: "Four runs",
    };
  }

  if (ball.extra_type === "bye" || ball.extra_type === "legbye") {
    const prefix = ball.extra_type === "bye" ? "b" : "lb";
    return {
      label: `${ball.extras}${prefix}`,
      className: "bg-surface-subtle text-ink border border-line",
      ariaLabel: `${ball.extras} ${ball.extra_type}`,
    };
  }

  if (ball.runs === 0 && ball.extras === 0) {
    return {
      label: "•",
      className: "bg-surface-subtle text-muted border border-line",
      ariaLabel: "Dot ball",
    };
  }

  return {
    label: String(ball.runs + ball.extras),
    className: "bg-surface text-ink border border-line",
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
