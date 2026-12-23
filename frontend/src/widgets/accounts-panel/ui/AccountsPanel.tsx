import { useQuery } from "@tanstack/react-query";
import { accountsOf } from "@/entities/account";
import { summaryQueries } from "@/entities/summary";
import { formatMoney } from "@/shared/lib";
import { Badge, EmptyState, numCell, Panel, Skeleton, Table } from "@/shared/ui";
import styles from "./AccountsPanel.module.css";

function level(ratio: number): "low" | "high" | "full" {
  return ratio >= 1 ? "full" : ratio >= 0.7 ? "high" : "low";
}

export function AccountsPanel() {
  const { data } = useQuery(summaryQueries.summary());
  const accounts = data ? accountsOf(data.resources) : null;
  return (
    <Panel title="Счета банка" hint="как их видит шлюз" flush>
      {!data ? (
        <Skeleton lines={4} />
      ) : !accounts ? (
        <EmptyState title="Ресурс bank.accounts не подключён" />
      ) : accounts.error ? (
        <EmptyState title="Банк не ответил">{accounts.error}</EmptyState>
      ) : (
        <Table aria-label="Счета">
          <thead>
            <tr>
              <th>Счёт</th>
              <th className={numCell}>Баланс</th>
              <th>Потрачено за день</th>
              <th>Статус</th>
            </tr>
          </thead>
          <tbody>
            {accounts.items.map((a) => {
              const spent = Number(a.spent_today);
              const limit = Number(a.daily_limit);
              const ratio = limit > 0 ? Math.min(spent / limit, 1) : 0;
              return (
                <tr key={a.id} className={a.status !== "open" ? styles.closed : undefined}>
                  <td>
                    <div>{a.name}</div>
                    <div className={styles.id}>{a.id}</div>
                  </td>
                  <td className={`${numCell} ${styles.balance}`}>{formatMoney(a.balance)}</td>
                  <td>
                    {limit > 0 ? (
                      <div className={styles.limit}>
                        <div className={styles.bar} aria-hidden>
                          <div
                            className={styles.fill}
                            data-level={level(ratio)}
                            style={{ width: `${ratio * 100}%` }}
                          />
                        </div>
                        <span className={styles.limitText}>
                          {formatMoney(a.spent_today)} из {formatMoney(a.daily_limit)}
                        </span>
                      </div>
                    ) : (
                      <span className={styles.limitText}>без лимита</span>
                    )}
                  </td>
                  <td>
                    <Badge tone={a.status === "open" ? "neutral" : "deny"}>
                      {a.status === "open" ? "Открыт" : "Закрыт"}
                    </Badge>
                  </td>
                </tr>
              );
            })}
          </tbody>
        </Table>
      )}
    </Panel>
  );
}
