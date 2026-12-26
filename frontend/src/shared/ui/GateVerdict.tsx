import type { ReactNode } from "react";
import { cn } from "@/shared/lib";
import { Gate } from "./Gate";
import styles from "./GateVerdict.module.css";
import type { GateKind } from "./tone";

interface Props {
  kind: GateKind;
  fresh?: boolean;
  size?: "medium" | "large";
  children: ReactNode;
}

/** Цвет только повторяет глиф и слово. */
export function GateVerdict({ kind, fresh, size = "medium", children }: Props) {
  return (
    <span className={cn(styles.verdict, styles[kind], size === "large" && styles.large)}>
      <Gate kind={kind} fresh={fresh} />
      <span>{children}</span>
    </span>
  );
}
