import { lookup } from "@/shared/lib";
import type { Tone } from "@/shared/ui";

export interface Lane {
  key: string;
  label: string;
  value: number;
  tone: Tone;
  kind: "pass" | "wait" | "stop";
  always: boolean;
}

type LaneSpec = Omit<Lane, "value">;

const LANES: [statuses: string[], lane: LaneSpec][] = [
  [
    ["executed"],
    { key: "executed", label: "исполнено", tone: "allow", kind: "pass", always: true },
  ],
  [
    ["pending_approval"],
    { key: "pending", label: "ждут вашего решения", tone: "approval", kind: "wait", always: true },
  ],
  [
    ["approved", "executing"],
    {
      key: "allowed",
      label: "разрешено, ещё не исполнено",
      tone: "allow",
      kind: "wait",
      always: false,
    },
  ],
  [["denied"], { key: "denied", label: "запретил шлюз", tone: "deny", kind: "stop", always: true }],
  [
    ["rejected"],
    { key: "rejected", label: "отклонил человек", tone: "deny", kind: "stop", always: true },
  ],
  [
    ["rolled_back"],
    { key: "rolled_back", label: "откачено", tone: "rollback", kind: "pass", always: true },
  ],
  [
    ["unknown"],
    { key: "unknown", label: "исход неизвестен", tone: "unknown", kind: "wait", always: false },
  ],
];

const REST: LaneSpec = {
  key: "rest",
  label: "отозвано или не дошло до исполнения",
  tone: "neutral",
  kind: "stop",
  always: false,
};

/** Сумма дорожек равна итогу: незнакомый статус попадает в последнюю. */
export function flowOf(intents: Readonly<Record<string, number>>): {
  total: number;
  lanes: Lane[];
} {
  const total = Object.values(intents).reduce((sum, count) => sum + count, 0);
  const known = LANES.map(([statuses, lane]) => ({
    ...lane,
    value: statuses.reduce((sum, status) => sum + (lookup(intents, status) ?? 0), 0),
  }));
  const rest = known.reduce((left, lane) => left - lane.value, total);
  return {
    total,
    lanes: [...known, { ...REST, value: rest }].filter((lane) => lane.always || lane.value > 0),
  };
}
