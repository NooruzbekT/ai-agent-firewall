import { useQuery } from "@tanstack/react-query";
import { customersOf, type Customer } from "@/entities/customer";
import { summaryQueries, systemState } from "@/entities/summary";
import { formatTime } from "@/shared/lib";
import { EmptyState, ErrorState, Mono, Panel, Skeleton, Table, TapeMark } from "@/shared/ui";
import { CustomerNote } from "./CustomerNote";
import styles from "./CustomersPanel.module.css";

function withNotesFirst(items: readonly Customer[]): Customer[] {
  return [...items].sort((a, b) => Number(b.notes !== "") - Number(a.notes !== ""));
}

export function CustomersPanel() {
  const { data, isPending, error, refetch } = useQuery(summaryQueries.summary());
  const customers = data ? customersOf(data.resources) : null;
  return (
    <Panel title="Клиенты CRM" flush>
      {isPending ? (
        <Skeleton lines={5} />
      ) : !data ? (
        <ErrorState title="Клиенты не загрузились" error={error} onRetry={() => void refetch()} />
      ) : customers?.error ? (
        <EmptyState
          title={<span className={styles.failed}>CRM {systemState(customers.error).text}</span>}
        >
          {systemState(customers.error).refuses
            ? "Новые действия агента с CRM шлюз запретит."
            : "Запрос повторяется сам."}
        </EmptyState>
      ) : !customers?.items.length ? (
        <EmptyState title="Клиентов нет" />
      ) : (
        <Table aria-label="Клиенты" className={styles.table}>
          <thead>
            <tr>
              <th>Клиент</th>
              <th>
                <span className={styles.untrusted}>
                  <TapeMark />
                  Заметки, чужой текст
                </span>
              </th>
            </tr>
          </thead>
          <tbody>
            {withNotesFirst(customers.items).map((customer) => (
              <tr key={customer.id}>
                <td className={styles.customer}>
                  <span className={customer.deleted_at ? styles.muted : undefined}>
                    {customer.name}
                  </span>
                  <div className={styles.id}>
                    <Mono>{customer.id}</Mono>
                  </div>
                  {customer.deleted_at && (
                    <div className={styles.id}>удалён в {formatTime(customer.deleted_at)}</div>
                  )}
                </td>
                <td>
                  {customer.notes ? (
                    <CustomerNote text={customer.notes} />
                  ) : (
                    <span className={styles.muted}>нет заметок</span>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </Table>
      )}
    </Panel>
  );
}
