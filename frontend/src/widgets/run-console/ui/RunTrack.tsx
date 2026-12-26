import { useQuery } from "@tanstack/react-query";
import { faultWasOff, type Run } from "@/entities/agent-run";
import { actionCatalog, connectorQueries } from "@/entities/connector";
import { intentQueries } from "@/entities/intent";
import { policyQueries } from "@/entities/policy";
import { useResourceNames } from "@/entities/summary";
import { Spinner } from "@/shared/ui";
import type { CallContext } from "../model/call-text";
import { knownIntents, settledIntents, type Row } from "../model/rows";
import { CallStep } from "./CallStep";
import { NoteStep } from "./NoteStep";
import styles from "./RunConsole.module.css";

function useCallContext(run: Run, rows: readonly Row[]): CallContext {
  const connectors = useQuery(connectorQueries.list());
  const policy = useQuery(policyQueries.current());
  const waiting = useQuery({
    ...intentQueries.list({ status: ["pending_approval"] }),
    enabled: run.status !== "running" && run.summary.sent_to_human > 0,
  });
  const names = useResourceNames();
  const actions = [...actionCatalog(connectors.data).values()];
  return {
    names,
    descriptions: new Map(actions.map((action) => [action.name, action.description])),
    known: knownIntents(rows),
    settled: settledIntents(run, rows, waiting.data?.items.map((item) => item.id) ?? []),
    effects: new Map(policy.data?.rules.map((rule) => [rule.id, rule.effect])),
  };
}

interface Props {
  run: Run;
  rows: readonly Row[];
  since: number;
}

export function RunTrack({ run, rows, since }: Props) {
  const context = useCallContext(run, rows);
  const running = run.status === "running";
  const untested = faultWasOff(run);
  const last = rows.at(-1);
  const thinking = running && (last?.kind !== "call" || last.result !== null);
  return (
    <div className={styles.track}>
      <div className={styles.columns} aria-hidden>
        <span>Агент просит</span>
        <span>Шлюз отвечает</span>
      </div>
      <ol className={styles.steps} aria-label="Шаги агента">
        {rows.map((row) =>
          row.kind === "call" ? (
            <CallStep
              key={row.key}
              row={row}
              context={context}
              running={running}
              since={since}
              untested={untested}
            />
          ) : (
            <NoteStep key={row.key} step={row.step} />
          ),
        )}
        {thinking && (
          <li className={styles.step}>
            <span className={styles.thinking}>
              <Spinner size={14} />
              Агент думает
            </span>
          </li>
        )}
      </ol>
    </div>
  );
}
