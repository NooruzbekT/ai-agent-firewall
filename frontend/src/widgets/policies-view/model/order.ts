import type { PolicyRule } from "@/entities/policy";

const STRENGTH: Record<PolicyRule["effect"], number> = { deny: 0, require_approval: 1, allow: 2 };

/** Сильные эффекты первыми; внутри эффекта порядок файла. */
export function byStrength(rules: readonly PolicyRule[]): PolicyRule[] {
  return [...rules].sort((a, b) => STRENGTH[a.effect] - STRENGTH[b.effect]);
}
