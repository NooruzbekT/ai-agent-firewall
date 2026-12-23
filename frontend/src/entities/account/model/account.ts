import type { GatewaySchema } from "@/shared/api";

export interface Account {
  id: string;
  name: string;
  balance: string;
  daily_limit: string;
  spent_today: string;
  status: string;
}

type Resource = GatewaySchema["ResourceView"];

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function text(value: unknown): string {
  return typeof value === "string" || typeof value === "number" ? String(value) : "";
}

/** null — ресурса нет в сводке; ошибка чтения — в `error`. */
export function accountsOf(
  resources: readonly Resource[],
): { items: Account[]; error: string | null } | null {
  const resource = resources.find((r) => r.connector === "bank" && r.resource === "accounts");
  if (!resource) return null;
  const raw = resource.data?.items;
  const items = Array.isArray(raw)
    ? raw.filter(isRecord).map((item) => ({
        id: text(item.id),
        name: text(item.name),
        balance: text(item.balance),
        daily_limit: text(item.daily_limit),
        spent_today: text(item.spent_today),
        status: text(item.status),
      }))
    : [];
  return { items, error: resource.error };
}
