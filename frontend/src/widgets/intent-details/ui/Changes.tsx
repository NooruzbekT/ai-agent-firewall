import {
  changeRows,
  ChangesTable,
  refusalText,
  rollbackRows,
  RollbackTable,
  type AdminIntent,
  type Intent,
} from "@/entities/intent";
import { systemFailure } from "@/shared/api";
import { systemWords } from "@/shared/lib";
import { Panel } from "@/shared/ui";
import styles from "./Changes.module.css";

interface Props {
  data: AdminIntent;
  names: ReadonlyMap<string, string>;
}

const NOT_SIMULATED = "not_simulated:policy_deny";
const OPEN = new Set(["pending_approval", "approved"]);
const DONE = new Set(["executed", "rolled_back"]);

function headOf({ status }: Intent): { title: string; heads: [string, string] } {
  if (DONE.has(status)) {
    return { title: "Что изменилось", heads: ["До операции", "После операции"] };
  }
  if (OPEN.has(status)) return { title: "Что изменится", heads: ["Сейчас", "Станет"] };
  return { title: "Расчёт шлюза", heads: ["Было", "Стало бы"] };
}

function sourceText({ preview, status }: Intent): string {
  const by =
    preview.simulation === "native"
      ? "Расчёт сделала сама система, ничего не меняя."
      : "Расчёт сделал шлюз по снимку данных.";
  if (!OPEN.has(status)) return by;
  return preview.reversibility === "compensatable" ? `${by} Действие можно будет откатить.` : by;
}

function emptyText({ preview }: Intent): string {
  if (preview.error === NOT_SIMULATED) {
    return "Расчёта нет: правила запрещают действие, систему не спрашивали.";
  }
  if (preview.error) return `Расчёта нет: ${systemFailure(preview.error)}.`;
  if (preview.simulation === "none") return "Расчёта нет: результат нельзя проверить заранее.";
  return "Расчёт не показал изменений в данных.";
}

function Rollback({ data, names }: Props) {
  const { intent, operation } = data;
  const compensation = operation?.compensation;
  const result = operation?.result ?? null;
  const system = systemWords(intent.action);
  if (!compensation || Object.keys(compensation.after).length === 0) {
    return (
      <p>
        {system.name} {system.confirmed} откат, но не {system.sent} состояние. {system.check}
      </p>
    );
  }
  return (
    <>
      <RollbackTable
        rows={rollbackRows(intent.preview.effects.diff, { result, compensation }, names)}
      />
      <p className={styles.note}>
        Состояние после отката {system.sent} {system.name}.
      </p>
    </>
  );
}

export function Changes({ data, names }: Props) {
  const { intent, operation } = data;
  const { title, heads } = headOf(intent);
  const refusal = refusalText(intent.preview);
  const rows = changeRows(intent.preview.effects.diff, names);
  return (
    <Panel title={title}>
      <div className={styles.body}>
        {operation?.status === "rolled_back" ? (
          <Rollback data={data} names={names} />
        ) : rows.length > 0 && refusal ? (
          <p>{refusal}</p>
        ) : rows.length > 0 ? (
          <>
            <ChangesTable rows={rows} title="" label={title} heads={heads} />
            <p className={styles.note}>{sourceText(intent)}</p>
          </>
        ) : (
          <p>{emptyText(intent)}</p>
        )}
        {intent.preview.reversibility === "irreversible" && OPEN.has(intent.status) && (
          <p className={styles.irreversible}>Отменить это действие будет нельзя.</p>
        )}
      </div>
    </Panel>
  );
}
