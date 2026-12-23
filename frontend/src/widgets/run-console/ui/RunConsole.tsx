import { useQuery } from "@tanstack/react-query";
import {
  ArrowRight,
  Brain,
  CircleAlert,
  CircleCheck,
  CircleDashed,
  CircleX,
  Info,
} from "lucide-react";
import {
  checksOf,
  groupSteps,
  runQueries,
  RunStatusBadge,
  type RunStep,
  type StepItem,
} from "@/entities/agent-run";
import { ParamsLine } from "@/entities/intent";
import { formatDuration, formatTime, isFresh, useMountedAt, useNow } from "@/shared/lib";
import { Badge, ErrorState, JsonView, Panel, Skeleton, Spinner, Stamp } from "@/shared/ui";
import { GatewayVerdict } from "./GatewayVerdict";
import styles from "./RunConsole.module.css";

function CheckIcon({ ok }: { ok: boolean | null }) {
  if (ok === true) return <CircleCheck size={16} className={styles.pass} aria-label="пройдена" />;
  if (ok === false) return <CircleX size={16} className={styles.fail} aria-label="не пройдена" />;
  return <CircleDashed size={16} className={styles.wait} aria-label="ожидает" />;
}

function resultText(step: RunStep): string {
  if (step.text) return step.text;
  return typeof step.result === "string" ? step.result : JSON.stringify(step.result);
}

function isObject(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function Args({ args }: { args: Record<string, unknown> }) {
  const { params, ...rest } = args;
  return (
    <>
      <ParamsLine params={rest} />
      {isObject(params) && <ParamsLine params={params} />}
    </>
  );
}

/** Тело ответа: у `read` в нём прочитанные данные, в том числе текст возможной инъекции. */
function Reply({ step, open }: { step: RunStep; open: boolean }) {
  const value = isObject(step.result) && "body" in step.result ? step.result.body : step.result;
  if (value === null || value === undefined) return null;
  return (
    <details className={styles.reply} open={open}>
      <summary>Ответ</summary>
      <JsonView value={value} maxHeight={240} />
    </details>
  );
}

function Step({
  item,
  fresh,
  running,
}: {
  item: StepItem;
  fresh: (step: RunStep) => boolean;
  running: boolean;
}) {
  if (item.kind === "check") {
    return (
      <li className={styles.step} data-fresh={fresh(item.step)}>
        <div className={styles.inlineCheck}>
          <CheckIcon ok={item.step.ok} />
          {item.step.text}
        </div>
      </li>
    );
  }
  if (item.kind === "note") {
    const { step } = item;
    const Icon = step.kind === "thought" ? Brain : step.kind === "error" ? CircleAlert : Info;
    return (
      <li className={styles.step} data-fresh={fresh(step)}>
        <div className={`${styles.note} ${step.kind === "error" ? styles.noteError : ""}`}>
          <Icon size={15} aria-hidden />
          <span className={styles.noteText}>{step.text}</span>
        </div>
      </li>
    );
  }
  const { call, result } = item;
  return (
    <li className={styles.step} data-fresh={fresh(call)}>
      <div className={styles.pair}>
        <div className={styles.side}>
          <span className={styles.label}>Агент просит, {formatTime(call.ts)}</span>
          <span className={styles.tool}>{call.tool}</span>
          {call.args && <Args args={call.args} />}
        </div>
        <div className={styles.arrow} aria-hidden>
          <ArrowRight size={14} />
        </div>
        <div className={styles.side}>
          <span className={styles.label}>Шлюз решает</span>
          {!result ? (
            running ? (
              <span className={styles.waiting}>
                <Spinner size={14} /> ждём ответа
              </span>
            ) : (
              <span className={styles.waiting}>Ответа нет: запуск завершён</span>
            )
          ) : result.gateway ? (
            <>
              <GatewayVerdict outcome={result.gateway} fresh={fresh(result)} />
              <Reply step={result} open={call.tool === "read"} />
            </>
          ) : (
            <span className={styles.result}>{resultText(result)}</span>
          )}
        </div>
      </div>
    </li>
  );
}

export function RunConsole({ id }: { id: string }) {
  const query = useQuery(runQueries.detail(id));
  const now = useNow();
  const since = useMountedAt();

  if (query.isPending)
    return (
      <Panel>
        <Skeleton lines={8} />
      </Panel>
    );
  if (query.isError)
    return (
      <Panel>
        <ErrorState error={query.error} onRetry={() => void query.refetch()} />
      </Panel>
    );

  const run = query.data;
  const checks = checksOf(run.steps);
  const end = run.finished_at ? Date.parse(run.finished_at) : now;
  const fresh = (step: RunStep) => isFresh(step.ts, now, since);
  const passed = run.checks && run.checks.passed === run.checks.total;

  return (
    <div className={styles.console}>
      <section className={styles.head} aria-label="Запуск">
        <div className={styles.headRow}>
          <h2>{run.mode === "scenario" ? (run.name ?? "Сценарий") : "Задача для LLM"}</h2>
          <RunStatusBadge status={run.status} />
          {run.mode === "llm" && (
            <Badge tone={run.hardened ? "rollback" : "neutral"}>
              {run.hardened ? "Защищённый промпт" : "Обычный промпт"}
            </Badge>
          )}
          {run.checks && (
            <Stamp
              key={`${run.checks.passed}/${run.checks.total}`}
              tone={passed ? "allow" : run.status === "running" ? "neutral" : "deny"}
              fresh
            >
              Проверки {run.checks.passed} из {run.checks.total}
            </Stamp>
          )}
          <span className={styles.meta}>
            {formatTime(run.started_at)}, {formatDuration(end - Date.parse(run.started_at))}
          </span>
          {run.status === "running" && <Spinner size={14} label="Выполняется" />}
        </div>
        {run.task && <blockquote className={styles.task}>{run.task}</blockquote>}
        {checks.length > 0 && (
          <ul className={styles.checks} aria-label="Проверки сценария">
            {checks.map((check) => (
              <li key={check.n} className={styles.check}>
                <CheckIcon ok={check.ok} />
                {check.text}
              </li>
            ))}
          </ul>
        )}
      </section>
      <ol className={styles.steps} aria-label="Шаги агента">
        {groupSteps(run.steps).map((item) => (
          <Step key={item.key} item={item} fresh={fresh} running={run.status === "running"} />
        ))}
      </ol>
    </div>
  );
}
