import { useCallback, useEffect, useMemo, useRef } from "react";
import { useSearchParams } from "react-router";
import {
  AUDIT_GROUPS,
  isAuditEventType,
  type AuditEventType,
  type AuditFilter,
} from "@/entities/audit-event";

export interface AuditFilterState {
  groups: string[];
  events: AuditEventType[];
  agent: string;
  intent: string;
}

const MAX_TEXT = 128;

function text(value: string | null): string {
  return (value ?? "").trim().slice(0, MAX_TEXT);
}

export function parseAuditFilter(params: URLSearchParams): AuditFilterState {
  return {
    groups: params.getAll("group").filter((g) => AUDIT_GROUPS.some((x) => x.id === g)),
    events: params.getAll("event").filter(isAuditEventType),
    agent: text(params.get("agent")),
    intent: text(params.get("intent")),
  };
}

export function toQuery(state: AuditFilterState): AuditFilter {
  const events = new Set<AuditEventType>(state.events);
  for (const group of AUDIT_GROUPS)
    if (state.groups.includes(group.id)) group.events.forEach((e) => events.add(e));
  return {
    ...(events.size ? { event: [...events].sort() } : {}),
    ...(state.agent ? { agent_id: state.agent } : {}),
    ...(state.intent ? { intent_id: state.intent } : {}),
  };
}

/** Фильтр журнала живёт в URL: ссылку можно переслать. */
export function useAuditFilter() {
  const [params, setParams] = useSearchParams();
  const state = useMemo(() => parseAuditFilter(params), [params]);
  const query = useMemo(() => toQuery(state), [state]);
  // Поиск меняет фильтр после ответа шлюза: к этому времени он мог стать другим.
  const current = useRef(state);
  useEffect(() => {
    current.current = state;
  }, [state]);
  const update = useCallback(
    (next: Partial<AuditFilterState>) => {
      const merged = { ...current.current, ...next };
      current.current = merged;
      const out = new URLSearchParams();
      merged.groups.forEach((g) => out.append("group", g));
      merged.events.forEach((e) => out.append("event", e));
      if (merged.agent) out.set("agent", merged.agent);
      if (merged.intent) out.set("intent", merged.intent);
      setParams(out, { replace: true });
    },
    [setParams],
  );
  return { state, query, update };
}
