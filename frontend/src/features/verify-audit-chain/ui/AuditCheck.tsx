import { formatTime } from "@/shared/lib";
import { Button } from "@/shared/ui";
import type { AuditCheckState } from "../model/useAuditCheck";
import styles from "./AuditCheck.module.css";

function text({ valid, problem, verifiedAt }: AuditCheckState): string | null {
  if (valid === null) return null;
  if (problem === "not_confirmed") return "Проверка не завершилась";
  if (!valid) return "Журнал повреждён";
  return verifiedAt
    ? `Полная проверка в ${formatTime(verifiedAt)}, всё цело`
    : "Новые записи целы. Полной проверки после запуска ещё не было.";
}

export function AuditCheck({ check }: { check: AuditCheckState }) {
  return (
    <div className={styles.check}>
      <span
        role="status"
        className={
          check.valid === false && check.problem !== "not_confirmed" ? styles.broken : undefined
        }
      >
        {check.pending ? "Проверяем все записи…" : text(check)}
      </span>
      <Button loading={check.pending} onClick={check.run}>
        Проверить сейчас
      </Button>
    </div>
  );
}
