import { useQuery } from "@tanstack/react-query";
import { accountsOf, type Account } from "@/entities/account";
import { summaryQueries, systemState } from "@/entities/summary";
import { cn, formatMoney } from "@/shared/lib";
import { EmptyState, ErrorState, Mono, numCell, Panel, Skeleton, Table } from "@/shared/ui";
import styles from "./AccountsPanel.module.css";

function Spent({ account }: { account: Account }) {
  if (Number(account.daily_limit) === 0)
    return <span className={styles.muted}>исходящие закрыты</span>;
  return (
    <>
      {formatMoney(account.spent_today)}{" "}
      <span className={styles.muted}>из {formatMoney(account.daily_limit)}</span>
    </>
  );
}

export function AccountsPanel() {
  const { data, isPending, error, refetch } = useQuery(summaryQueries.summary());
  const accounts = data ? accountsOf(data.resources) : null;
  return (
    <Panel title="Счета банка" flush>
      {isPending ? (
        <Skeleton lines={4} />
      ) : !data ? (
        <ErrorState title="Счета не загрузились" error={error} onRetry={() => void refetch()} />
      ) : accounts?.error ? (
        <EmptyState
          title={<span className={styles.failed}>Банк {systemState(accounts.error).text}</span>}
        >
          Балансы неизвестны.{" "}
          {systemState(accounts.error).refuses
            ? "Новые действия агента с банком шлюз запретит."
            : "Запрос повторяется сам."}
        </EmptyState>
      ) : !accounts?.items.length ? (
        <EmptyState title="Счетов нет" />
      ) : (
        <Table aria-label="Счета">
          <thead>
            <tr>
              <th>Счёт</th>
              <th className={numCell}>Баланс</th>
              <th className={numCell}>Потрачено сегодня</th>
            </tr>
          </thead>
          <tbody>
            {accounts.items.map((account) => {
              const closed = account.status !== "open";
              return (
                <tr key={account.id} className={cn(closed && styles.muted)}>
                  <td>
                    {account.name}
                    <div className={styles.id}>
                      <Mono>{account.id}</Mono>
                      {closed && " закрыт"}
                    </div>
                  </td>
                  <td className={cn(numCell, styles.balance)}>{formatMoney(account.balance)}</td>
                  <td className={cn(numCell, styles.spent)}>
                    <Spent account={account} />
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
