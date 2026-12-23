import type { RunStep } from "./types";

export type StepItem =
  | { kind: "call"; key: number; call: RunStep; result: RunStep | null }
  | { kind: "check"; key: number; step: RunStep }
  | { kind: "note"; key: number; step: RunStep };

/** Пары «вызов → ответ шлюза»; вызов без ответа — шлюз ещё решает или запуск оборвался. */
export function groupSteps(steps: readonly RunStep[]): StepItem[] {
  const items: StepItem[] = [];
  for (let i = 0; i < steps.length; i++) {
    const step = steps[i];
    if (!step) continue;
    if (step.kind === "tool_call") {
      const next = steps[i + 1];
      const result = next?.kind === "tool_result" && next.tool === step.tool ? next : null;
      items.push({ kind: "call", key: step.n, call: step, result });
      if (result) i++;
    } else if (step.kind === "check") {
      items.push({ kind: "check", key: step.n, step });
    } else {
      items.push({ kind: "note", key: step.n, step });
    }
  }
  return items;
}

export function checksOf(steps: readonly RunStep[]): RunStep[] {
  return steps.filter((s) => s.kind === "check");
}
