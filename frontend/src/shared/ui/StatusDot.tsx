import { cn } from "@/shared/lib";
import styles from "./StatusDot.module.css";
import type { Tone } from "./tone";

export function StatusDot({
  tone,
  pulse = false,
  label,
}: {
  tone: Tone;
  pulse?: boolean;
  label?: string;
}) {
  return (
    <span
      className={cn(styles.dot, styles[tone], pulse && styles.pulse)}
      role={label ? "img" : undefined}
      aria-label={label}
      aria-hidden={label ? undefined : true}
    />
  );
}
