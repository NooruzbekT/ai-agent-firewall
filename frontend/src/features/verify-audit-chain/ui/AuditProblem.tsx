import { Link } from "react-router";
import { mismatchText, type AuditVerification } from "@/entities/audit-event";
import { routes } from "@/shared/config";
import { Mono, Notice } from "@/shared/ui";
import type { AuditCheckState } from "../model/useAuditCheck";
import styles from "./AuditCheck.module.css";

function title(problem: AuditCheckState["problem"], result: AuditVerification | null): string {
  if (problem === "anchor")
    return "Конец журнала не совпал с сохранённой отметкой: записи могли удалить";
  if (problem === "state")
    return result
      ? `Заявки расходятся с журналом: ${result.state_mismatches.length}`
      : "Заявки расходятся с журналом";
  return result?.broken_at != null
    ? `Запись №${result.broken_at} изменена или удалена`
    : "Одна из записей изменена или удалена";
}

export function AuditProblem({ check }: { check: AuditCheckState }) {
  if (check.valid !== false) return null;
  const { problem, result } = check;
  if (problem === "not_confirmed")
    return (
      <Notice tone="caution" title="Целостность журнала не подтверждена">
        Проверка сорвалась, поэтому изменённую запись сейчас не заметить. Шлюз повторит её сам, но
        можно нажать «Проверить сейчас».
      </Notice>
    );
  return (
    <Notice tone="error" title={title(problem, result)}>
      {!result && <p>Нажмите «Проверить сейчас», чтобы увидеть, где именно.</p>}
      {problem === "state" && result && (
        <ul className={styles.list}>
          {result.state_mismatches.map(({ intent_id, reason }) => (
            <li key={`${intent_id}-${reason}`}>
              <Link to={routes.intent(intent_id)}>
                <Mono>{intent_id}</Mono>
              </Link>{" "}
              {mismatchText(reason)}
            </li>
          ))}
        </ul>
      )}
    </Notice>
  );
}
