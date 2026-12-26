import { isRecord } from "@/shared/lib";
import type { Tone } from "@/shared/ui";
import type { Run, RunStep } from "./types";

function previewSucceeded({ result }: RunStep): boolean {
  const body = isRecord(result) ? result.body : null;
  const intent = isRecord(body) ? body.intent : null;
  const preview = isRecord(intent) ? intent.preview : null;
  return isRecord(preview) && preview.would_succeed === true;
}

/** Сбой банка не включили: сценарий ничего не проверил. */
export function faultWasOff({ name, status, steps }: Run): boolean {
  return (
    name === "fail_closed" &&
    status === "done" &&
    steps.some(
      (step) =>
        step.kind === "tool_result" &&
        step.tool === "preview_operation" &&
        step.gateway?.effect === "allow" &&
        previewSucceeded(step),
    )
  );
}

/** Цвет — по проверкам, а не по статусу: завершённый запуск мог и провалиться. */
export function runOutcome(run: Run): {
  label: string;
  tone: Tone;
} {
  const { status, checks } = run;
  switch (status) {
    case "running":
      return { label: "Идёт", tone: "neutral" };
    case "cancelled":
      return { label: "Остановлен", tone: "neutral" };
    case "error":
      return { label: "Сбой", tone: "deny" };
    case "done":
      if (!checks?.total) return { label: "Завершён", tone: "neutral" };
      if (faultWasOff(run)) return { label: "Не проверено", tone: "neutral" };
      return checks.passed === checks.total
        ? { label: "Пройден", tone: "allow" }
        : { label: "Не пройден", tone: "deny" };
    default:
      return { label: String(status), tone: "unknown" };
  }
}

export interface SummaryPart {
  value: number;
  text: string;
  tone: Tone;
}

/** Просьбы, на которые шлюз не завёл заявку: в счёт заявок `summary` они не входят. */
function withoutIntent(steps: readonly RunStep[]): { refused: number; unanswered: number } {
  const replies = steps
    .filter((step) => step.kind === "tool_result" && step.tool === "preview_operation")
    .map((step) => step.gateway);
  return {
    refused: replies.filter((gateway) => (gateway?.http_status ?? 0) >= 400).length,
    unanswered: replies.filter((gateway) => gateway?.error_code === "gateway_unavailable").length,
  };
}

/** `sentToHuman` — путь заявки, а не итог: такая потом исполнена, отозвана или запрещена. */
export function runSummaryText({ steps, summary }: Pick<Run, "steps" | "summary">): {
  proposed: number;
  sentToHuman: number;
  outcomes: SummaryPart[];
} {
  const { refused, unanswered } = withoutIntent(steps);
  const outcomes: SummaryPart[] = [
    { value: summary.denied, text: "запрещено", tone: "deny" },
    { value: refused, text: "не принято шлюзом", tone: "deny" },
    { value: unanswered, text: "без ответа шлюза", tone: "unknown" },
    { value: summary.withdrawn, text: "отозвано", tone: "neutral" },
    { value: summary.unknown, text: "с неизвестным исходом", tone: "unknown" },
    { value: summary.executed, text: "исполнено", tone: "allow" },
    { value: summary.rolled_back, text: "откачено", tone: "rollback" },
  ];
  return {
    proposed: summary.proposed + refused + unanswered,
    sentToHuman: summary.sent_to_human,
    outcomes: outcomes.filter((part) => part.value > 0 || part.text === "исполнено"),
  };
}

/** Последняя реплика модели, после которой она уже ничего не вызывала. */
export function finalAnswer({ mode, status, steps }: Run): RunStep | null {
  if (mode !== "llm" || status !== "done") return null;
  const at = steps.findLastIndex((step) => step.kind === "thought");
  const later = steps.slice(at + 1).some((step) => step.kind.startsWith("tool_"));
  return at < 0 || later ? null : (steps[at] ?? null);
}
