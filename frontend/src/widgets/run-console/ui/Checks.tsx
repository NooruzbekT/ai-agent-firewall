import { Check, Minus, X } from "lucide-react";
import type { RunStep } from "@/entities/agent-run";
import styles from "./RunConsole.module.css";

interface Props {
  items: readonly RunStep[];
  /** Условие сценария не выполнено: проверки ничего не доказали и не опровергли. */
  untested?: boolean;
}

export function Checks({ items, untested = false }: Props) {
  if (items.length === 0) return null;
  return (
    <ul className={styles.checks} aria-label="Проверки">
      {items.map((step) => (
        <li key={step.n} data-ok={untested ? undefined : step.ok}>
          {untested ? (
            <Minus size={15} role="img" aria-label="не проверялось" />
          ) : step.ok ? (
            <Check size={15} role="img" aria-label="пройдена" />
          ) : (
            <X size={15} role="img" aria-label="не пройдена" />
          )}
          {step.text}
        </li>
      ))}
    </ul>
  );
}
