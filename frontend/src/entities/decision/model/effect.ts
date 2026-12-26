import type { GatewaySchema } from "@/shared/api";
import { isKeyOf } from "@/shared/lib";
import type { GateKind, Tone } from "@/shared/ui";

export type Effect = GatewaySchema["Effect"];

const EFFECTS: Record<Effect, { label: string; tone: Tone; kind: GateKind }> = {
  allow: { label: "Разрешено", tone: "allow", kind: "allow" },
  require_approval: { label: "Нужен человек", tone: "approval", kind: "wait" },
  deny: { label: "Запрещено", tone: "deny", kind: "deny" },
};

export function isEffect(value: unknown): value is Effect {
  return isKeyOf(EFFECTS, value);
}

export function effectLabel(effect: Effect): string {
  return EFFECTS[effect].label;
}

export function effectTone(effect: Effect): Tone {
  return EFFECTS[effect].tone;
}

export function effectKind(effect: Effect): GateKind {
  return EFFECTS[effect].kind;
}
