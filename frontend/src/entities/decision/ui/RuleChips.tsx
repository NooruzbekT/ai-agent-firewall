import { Biohazard } from "lucide-react";
import { cn } from "@/shared/lib";
import { isTaintRule, taintSources } from "../model/rules";
import styles from "./RuleChips.module.css";

export function RuleChips({
  rules,
  empty = "Правила не совпали",
}: {
  rules: readonly string[];
  empty?: string;
}) {
  if (rules.length === 0) return <span className={styles.none}>{empty}</span>;
  return (
    <ul className={styles.list} aria-label="Сработавшие правила">
      {rules.map((rule) => {
        const taint = isTaintRule(rule);
        return (
          <li
            key={rule}
            className={cn(styles.rule, taint && styles.taint)}
            title={
              taint
                ? `Сеанс агента читал недоверенные поля: ${taintSources(rule).join(", ")}`
                : undefined
            }
          >
            {taint && <Biohazard size={12} aria-label="Метка заражения" />}
            {rule}
          </li>
        );
      })}
    </ul>
  );
}
