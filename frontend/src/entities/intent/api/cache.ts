import type { QueryClient } from "@tanstack/react-query";
import { auditKeys } from "@/entities/audit-event/@x/intent";
import { summaryKeys } from "@/entities/summary/@x/intent";
import type { GatewaySchema } from "@/shared/api";
import { intentKeys } from "../model/keys";
import type { AdminIntent, Intent, IntentFilter } from "../model/types";

type Page = GatewaySchema["IntentsPage"];

/** Решение — сразу в кэш: заявка уходит из списков, чей фильтр статуса его не включает. */
export function putIntent(client: QueryClient, intent: Intent): void {
  for (const query of client.getQueryCache().findAll({ queryKey: intentKeys.lists() })) {
    const filter = query.queryKey[2] as IntentFilter | undefined;
    const keep = !filter?.status || filter.status.includes(intent.status);
    client.setQueryData<Page>(query.queryKey, (old) =>
      old
        ? {
            ...old,
            items: keep
              ? old.items.map((item) => (item.id === intent.id ? intent : item))
              : old.items.filter((item) => item.id !== intent.id),
          }
        : old,
    );
  }
  client.setQueryData<AdminIntent>(intentKeys.detail(intent.id), (old) =>
    old ? { ...old, intent } : old,
  );
}

/** После решения по заявке. Без await: экран не ждёт перезапроса списков. */
export function refreshIntents(client: QueryClient): void {
  for (const queryKey of [intentKeys.all, summaryKeys.all, auditKeys.all]) {
    void client.invalidateQueries({ queryKey });
  }
}
