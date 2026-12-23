import type { Tone } from "@/shared/ui";
import type { RunStatus } from "./types";

const STATUSES: Record<RunStatus, { label: string; tone: Tone }> = {
  running: { label: "Выполняется", tone: "neutral" },
  done: { label: "Завершён", tone: "allow" },
  error: { label: "Ошибка", tone: "deny" },
};

export function runStatusLabel(status: RunStatus): string {
  return STATUSES[status].label;
}

export function runStatusTone(status: RunStatus): Tone {
  return STATUSES[status].tone;
}
