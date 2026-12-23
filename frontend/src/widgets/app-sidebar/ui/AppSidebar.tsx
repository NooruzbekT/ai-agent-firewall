import { useQuery } from "@tanstack/react-query";
import {
  ArrowLeftRight,
  Bot,
  FileCode2,
  Hand,
  LayoutDashboard,
  Plug,
  ScrollText,
} from "lucide-react";
import type { ComponentType } from "react";
import { NavLink } from "react-router";
import { runQueries } from "@/entities/agent-run";
import { summaryQueries } from "@/entities/summary";
import { routes } from "@/shared/config";
import { StatusDot, type Tone } from "@/shared/ui";
import styles from "./AppSidebar.module.css";
import { Mark } from "./Mark";

const NAV: {
  to: string;
  label: string;
  icon: ComponentType<{ size?: number }>;
  end?: boolean;
  pending?: boolean;
}[] = [
  { to: routes.overview, label: "Обзор", icon: LayoutDashboard, end: true },
  { to: routes.agent, label: "Агент", icon: Bot },
  { to: routes.approvals, label: "Подтверждения", icon: Hand, pending: true },
  { to: routes.operations, label: "Операции", icon: ArrowLeftRight },
  { to: routes.audit, label: "Журнал", icon: ScrollText },
  { to: routes.policies, label: "Политики", icon: FileCode2 },
  { to: routes.connectors, label: "Коннекторы", icon: Plug },
];

function Service({ label, tone, state }: { label: string; tone: Tone; state: string }) {
  return (
    <div className={styles.service}>
      <StatusDot tone={tone} />
      <span>{label}</span>
      <span className={styles.serviceState}>{state}</span>
    </div>
  );
}

export function AppSidebar() {
  const summary = useQuery(summaryQueries.summary());
  const health = useQuery(runQueries.health());
  const pending = summary.data?.counters.intents.pending_approval ?? 0;
  const resource = (connector: string) =>
    summary.data?.resources.find((r) => r.connector === connector);

  const gatewayUp = summary.isSuccess && !summary.isError;
  const connecting = summary.isPending;
  const systems = (["bank", "crm"] as const).map((name) => {
    const r = resource(name);
    const ok = gatewayUp && r !== undefined && r.error === null;
    return { name, ok, known: gatewayUp && r !== undefined };
  });

  return (
    <aside className={styles.sidebar} aria-label="Навигация">
      <NavLink to={routes.overview} className={styles.brand} viewTransition>
        <span className={styles.mark}>
          <Mark />
        </span>
        <span className={styles.brandText}>
          <span className={styles.name}>Agent Firewall</span>
          <span className={styles.sub}>шлюз действий агента</span>
        </span>
      </NavLink>
      <nav className={styles.nav}>
        {NAV.map(({ to, label, icon: Icon, end, pending: showPending }) => (
          <NavLink key={to} to={to} end={end} className={styles.link} viewTransition>
            <Icon size={17} />
            {label}
            {showPending && pending > 0 && (
              <span
                key={pending}
                className={styles.count}
                data-fresh="true"
                aria-label={`ждут решения: ${pending}`}
              >
                {pending}
              </span>
            )}
          </NavLink>
        ))}
      </nav>
      <div className={styles.footer} aria-label="Сервисы">
        <Service
          label="Шлюз"
          tone={connecting ? "neutral" : gatewayUp ? "allow" : "deny"}
          state={connecting ? "подключение" : gatewayUp ? "работает" : "нет связи"}
        />
        <Service
          label="Агент"
          tone={
            health.isPending
              ? "neutral"
              : health.isSuccess
                ? health.data.llm
                  ? "allow"
                  : "approval"
                : "deny"
          }
          state={
            health.isPending
              ? "подключение"
              : health.isSuccess
                ? health.data.llm
                  ? "LLM готова"
                  : "без LLM"
                : "нет связи"
          }
        />
        {systems.map((s) => (
          <Service
            key={s.name}
            label={s.name === "bank" ? "Банк" : "CRM"}
            tone={s.known ? (s.ok ? "allow" : "deny") : "neutral"}
            state={s.known ? (s.ok ? "доступен" : "сбой") : "—"}
          />
        ))}
      </div>
    </aside>
  );
}
