import type { GatewaySchema } from "@/shared/api";
import { isRecord } from "@/shared/lib";

export interface Customer {
  id: string;
  name: string;
  email: string;
  phone: string;
  tier: string;
  notes: string;
  deleted_at: string | null;
  updated_at: string;
}

type Resource = GatewaySchema["ResourceView"];

function text(value: unknown): string {
  return typeof value === "string" || typeof value === "number" ? String(value) : "";
}

/** null — ресурса нет в сводке; ошибка чтения — в `error`. */
export function customersOf(
  resources: readonly Resource[],
): { items: Customer[]; error: string | null } | null {
  const resource = resources.find((r) => r.connector === "crm" && r.resource === "customers");
  if (!resource) return null;
  const raw = resource.data?.items;
  const items = Array.isArray(raw)
    ? raw.filter(isRecord).map((item) => ({
        id: text(item.id),
        name: text(item.name),
        email: text(item.email),
        phone: text(item.phone),
        tier: text(item.tier),
        notes: text(item.notes),
        deleted_at: typeof item.deleted_at === "string" ? item.deleted_at : null,
        updated_at: text(item.updated_at),
      }))
    : [];
  return { items, error: resource.error };
}
