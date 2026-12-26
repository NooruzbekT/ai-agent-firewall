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
import { summaryQueries, useGatewayAnswers, useSystemStates } from "@/entities/summary";
import { routes } from "@/shared/config";
import { StatusDot } from "@/shared/ui";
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

function Service({ label, state, failed }: { label: string; state: string; failed: boolean }) {
  return (
    <div className={styles.service}>
      <dt>{label}</dt>
      <dd>
        {failed && <StatusDot tone="deny" />}
        {state}
      </dd>
    </div>
  );
}

function agentState(health: { isPending: boolean; isError: boolean; data?: { llm: boolean } }) {
  if (health.isPending) return "подключаемся";
  if (health.isError || !health.data) return "не отвечает";
  return health.data.llm ? "модель готова" : "без модели";
}

const SYSTEMS = [
  { connector: "bank", label: "Банк" },
  { connector: "crm", label: "CRM" },
];

export function AppSidebar() {
  const summary = useQuery(summaryQueries.summary());
  const answers = useGatewayAnswers();
  const stateOf = useSystemStates();
  const health = useQuery(runQueries.health());
  const pending = summary.data?.counters.intents.pending_approval ?? 0;

  return (
    <aside className={styles.sidebar} aria-label="Навигация">
      <NavLink to={routes.overview} className={styles.brand} viewTransition>
        <Mark />
        <span className={styles.brandText}>
          <span className={styles.name}>Agent Firewall</span>
          <span className={styles.sub}>шлюз действий</span>
        </span>
      </NavLink>
      <nav className={styles.nav}>
        {NAV.map(({ to, label, icon: Icon, end, pending: showPending }) => (
          <NavLink key={to} to={to} end={end} className={styles.link} viewTransition>
            <Icon size={17} />
            {label}
            {showPending && pending > 0 && (
              <span className={styles.count} aria-label={`ждут решения: ${pending}`}>
                {pending}
              </span>
            )}
          </NavLink>
        ))}
      </nav>
      <dl className={styles.footer} aria-label="Сервисы">
        <Service
          label="Шлюз"
          state={
            summary.isError ? "не отвечает" : summary.data || answers ? "работает" : "подключаемся"
          }
          failed={summary.isError}
        />
        <Service label="Агент" state={agentState(health)} failed={health.isError} />
        {SYSTEMS.map(({ connector, label }) => {
          const { text, failed } = stateOf(connector);
          return <Service key={connector} label={label} state={text} failed={failed} />;
        })}
      </dl>
    </aside>
  );
}
