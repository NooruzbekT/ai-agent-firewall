import { Mono } from "@/shared/ui";
import type { ActionCatalog } from "../model/catalog";

export function ActionTitle({ action, catalog }: { action: string; catalog: ActionCatalog }) {
  const description = catalog.get(action)?.description;
  return (
    <span style={{ display: "grid", gap: 2 }}>
      <span style={{ fontWeight: 500 }}>{description ?? action}</span>
      {description && <Mono muted>{action}</Mono>}
    </span>
  );
}
