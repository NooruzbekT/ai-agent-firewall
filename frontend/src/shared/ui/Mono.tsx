import type { ReactNode } from "react";
import { cn } from "@/shared/lib";
import styles from "./Mono.module.css";

export function Mono({
  children,
  muted = false,
  title,
}: {
  children: ReactNode;
  muted?: boolean;
  title?: string;
}) {
  return (
    <span className={cn(styles.mono, muted && styles.muted)} title={title}>
      {children}
    </span>
  );
}
