import { useQuery } from "@tanstack/react-query";
import { Link } from "react-router";
import { chaosLabel, connectorQueries } from "@/entities/connector";
import { routes } from "@/shared/config";

// Остальные сбои проверке перевода не мешают: медленного ответа шлюз дожидается.
const BLOCKING = new Set<string>(["error_500", "timeout"]);

/** Сбой для `fail_closed` включает оператор, а не сценарий. */
export function FaultHint() {
  const connectors = useQuery(connectorQueries.list());
  const bank = connectors.data?.find((connector) => connector.name === "bank");
  const broken = BLOCKING.has(bank?.chaos_mode ?? "none");
  return (
    <>
      {broken
        ? "Сбой банка включён, можно запускать. "
        : `Сначала включите сбой «${chaosLabel("error_500")}»: `}
      <Link to={routes.connectors} viewTransition>
        Коннекторы, Банк
      </Link>
    </>
  );
}
