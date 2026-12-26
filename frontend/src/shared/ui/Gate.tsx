import type { ReactNode } from "react";
import { cn } from "@/shared/lib";
import styles from "./Gate.module.css";
import type { GateKind } from "./tone";

// Слева просьба агента, посередине барьер шлюза, справа исход. pathLength нужен прорисовке.
const OUTCOME: Record<GateKind, ReactNode> = {
  allow: <path pathLength={1} d="M30 10H52M47 5l5 5-5 5" />,
  wait: <path className={styles.dashed} d="M33 10H54" />,
  deny: <path pathLength={1} d="M10 6l8 8M18 6l-8 8" />,
  back: <path pathLength={1} d="M30 6H45a4 4 0 0 1 0 8H33M37 10l-4 4 4 4" />,
  unknown: <path pathLength={1} d="M33 10h1M40 10h1M47 10h1" />,
  none: <path pathLength={1} d="M30 10H52" />,
};

/** Глиф прохода через шлюз. Скрыт от скринридера: рядом всегда стоит слово. */
export function Gate({ kind, fresh = false }: { kind: GateKind; fresh?: boolean }) {
  return (
    <svg
      className={cn(styles.gate, styles[kind], fresh && styles.fresh)}
      viewBox="0 0 56 20"
      aria-hidden="true"
    >
      <path className={styles.ask} d={kind === "deny" ? "M2 10H6" : "M2 10H24"} />
      <rect className={styles.barrier} x="26.5" y="0" width="3" height="20" rx="1.5" />
      <g className={styles.outcome}>{OUTCOME[kind]}</g>
    </svg>
  );
}
