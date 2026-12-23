import type { ReactNode } from "react";
import { cn } from "@/shared/lib";
import styles from "./Badge.module.css";
import type { Tone } from "./tone";

interface Props {
  tone?: Tone;
  dot?: boolean;
  title?: string;
  children: ReactNode;
}

export function Badge({ tone = "neutral", dot = false, title, children }: Props) {
  return (
    <span className={cn(styles.badge, styles[tone], dot && styles.dot)} title={title}>
      {children}
    </span>
  );
}
