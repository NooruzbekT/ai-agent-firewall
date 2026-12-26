import type { RunStep } from "@/entities/agent-run";
import { cn } from "@/shared/lib";
import { Markdown } from "@/shared/ui";
import { Checks } from "./Checks";
import styles from "./RunConsole.module.css";

export function NoteStep({ step }: { step: RunStep }) {
  const failed = step.kind === "error" || step.ok === false;
  return (
    <li className={styles.step}>
      {step.kind === "check" ? (
        <div className={styles.answered}>
          <Checks items={[step]} />
        </div>
      ) : (
        <div className={cn(styles.answered, styles.note, failed && styles.deny)}>
          {step.kind === "thought" ? <Markdown text={step.text ?? ""} /> : step.text}
        </div>
      )}
    </li>
  );
}
