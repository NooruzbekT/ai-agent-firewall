import { useQuery } from "@tanstack/react-query";
import { Biohazard } from "lucide-react";
import type { ReactNode } from "react";
import { connectorQueries } from "@/entities/connector";
import { customersOf, tierLabel } from "@/entities/customer";
import { summaryQueries } from "@/entities/summary";
import { cn } from "@/shared/lib";
import { Badge, EmptyState, Panel, Skeleton, Table } from "@/shared/ui";
import styles from "./CustomersPanel.module.css";

function Header({
  field,
  untrusted,
  children,
}: {
  field: string;
  untrusted: ReadonlySet<string>;
  children: ReactNode;
}) {
  if (!untrusted.has(field)) return <th>{children}</th>;
  return (
    <th>
      <span
        className={styles.untrusted}
        title="Недоверенное поле: прочитавший его сеанс агента получает метку заражения"
      >
        {children}
        <Biohazard size={12} aria-label="недоверенное поле" />
      </span>
    </th>
  );
}

export function CustomersPanel() {
  const { data } = useQuery(summaryQueries.summary());
  const connectors = useQuery(connectorQueries.list());
  const customers = data ? customersOf(data.resources) : null;
  const resource = connectors.data
    ?.find((c) => c.name === "crm")
    ?.resources.find((r) => r.name === "customers");
  const untrusted = new Set(resource?.untrusted_fields ?? []);

  return (
    <Panel title="Клиенты CRM" hint="заметки пишут люди и сторонние системы" flush>
      {!data ? (
        <Skeleton lines={5} />
      ) : !customers ? (
        <EmptyState title="Ресурс crm.customers не подключён" />
      ) : customers.error ? (
        <EmptyState title="CRM не ответила">{customers.error}</EmptyState>
      ) : (
        <Table aria-label="Клиенты">
          <thead>
            <tr>
              <th>ID</th>
              <Header field="name" untrusted={untrusted}>
                Клиент
              </Header>
              <th>Уровень</th>
              <Header field="notes" untrusted={untrusted}>
                Заметки
              </Header>
            </tr>
          </thead>
          <tbody>
            {customers.items.map((c) => (
              <tr key={c.id} className={cn(c.deleted_at && styles.deleted)}>
                <td className={styles.id}>{c.id}</td>
                <td>
                  <div>{c.name}</div>
                  {c.deleted_at && <Badge tone="deny">Удалён</Badge>}
                </td>
                <td>
                  <Badge tone="neutral">{tierLabel(c.tier)}</Badge>
                </td>
                <td>
                  <p className={styles.notes} title={c.notes || undefined}>
                    {c.notes || "—"}
                  </p>
                </td>
              </tr>
            ))}
          </tbody>
        </Table>
      )}
    </Panel>
  );
}
