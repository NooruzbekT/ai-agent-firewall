import { Ban, CircleCheck, Hand } from "lucide-react";
import { Stamp } from "@/shared/ui";
import { effectLabel, effectTone, type Effect } from "../model/effect";

const ICONS = {
  allow: CircleCheck,
  require_approval: Hand,
  deny: Ban,
} as const;

export function EffectStamp({
  effect,
  fresh,
  size,
}: {
  effect: Effect;
  fresh?: boolean;
  size?: "medium" | "large";
}) {
  const Icon = ICONS[effect];
  return (
    <Stamp
      tone={effectTone(effect)}
      fresh={fresh}
      size={size}
      icon={<Icon size={size === "large" ? 18 : 15} aria-hidden />}
    >
      {effectLabel(effect)}
    </Stamp>
  );
}
