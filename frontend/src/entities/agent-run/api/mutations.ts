import { useMutation, useQueryClient } from "@tanstack/react-query";
import { agent, unwrap, type AgentSchema } from "@/shared/api";
import { runKeys } from "../model/keys";
import type { Run } from "../model/types";

export function useStartRun({
  errorTitle,
  onStarted,
}: {
  errorTitle: string;
  onStarted: (run: Run) => unknown;
}) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (body: AgentSchema["RunRequest"]) => unwrap(agent.POST("/runs", { body })),
    meta: { errorTitle },
    onSuccess: async (run) => {
      client.setQueryData(runKeys.detail(run.id), run);
      await onStarted(run);
      await client.invalidateQueries({ queryKey: runKeys.list() });
    },
  });
}
