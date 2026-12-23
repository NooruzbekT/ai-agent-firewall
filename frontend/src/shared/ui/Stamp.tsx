import type { ReactNode } from "react";
import { cn } from "@/shared/lib";
import styles from "./Stamp.module.css";
import type { Tone } from "./tone";

interface Props {
  tone: Tone;
  fresh?: boolean;
  size?: "medium" | "large";
  icon?: ReactNode;
  children: ReactNode;
}

export function Stamp({ tone, fresh = false, size = "medium", icon, children }: Props) {
  return (
    <span
      className={cn(
        styles.stamp,
        styles[tone],
        fresh && styles.fresh,
        size === "large" && styles.large,
      )}
    >
      {icon}
      {children}
    </span>
  );
}
