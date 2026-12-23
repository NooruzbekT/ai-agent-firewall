import type { GatewaySchema } from "@/shared/api";
import type { Tone } from "@/shared/ui";

export type Effect = GatewaySchema["Effect"];

const EFFECTS: Record<Effect, { label: string; tone: Tone }> = {
  allow: { label: "Разрешено", tone: "allow" },
  require_approval: { label: "Нужно подтверждение", tone: "approval" },
  deny: { label: "Запрещено", tone: "deny" },
};

export function isEffect(value: unknown): value is Effect {
  return typeof value === "string" && value in EFFECTS;
}

export function effectLabel(effect: Effect): string {
  return EFFECTS[effect].label;
}

export function effectTone(effect: Effect): Tone {
  return EFFECTS[effect].tone;
}
