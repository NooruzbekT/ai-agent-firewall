import { useQuery } from "@tanstack/react-query";
import { summaryQueries } from "./queries";

/** Сводка ждёт банк и CRM: пока её нет, живой ли шлюз, говорит его `/health`. */
export function useGatewayAnswers(): boolean {
  const { isPending } = useQuery(summaryQueries.summary());
  const health = useQuery({ ...summaryQueries.health(), enabled: isPending });
  return isPending && health.isSuccess;
}
