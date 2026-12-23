import type { Connector, ConnectorAction } from "./types";

export type ActionCatalog = ReadonlyMap<string, ConnectorAction>;

export function actionCatalog(connectors: readonly Connector[] | undefined): ActionCatalog {
  const map = new Map<string, ConnectorAction>();
  for (const connector of connectors ?? []) {
    for (const action of connector.actions) map.set(action.name, action);
  }
  return map;
}
