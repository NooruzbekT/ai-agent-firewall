import { useMutation, useQueryClient } from "@tanstack/react-query";
import { auditKeys } from "@/entities/audit-event";
import { policyKeys } from "@/entities/policy";
import { ApiError, gateway, unwrap } from "@/shared/api";
import { visibleLine } from "@/shared/lib";
import { toast } from "@/shared/ui";

export function useReloadPolicies() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: () => unwrap(gateway.POST("/admin/policies/reload")),
    meta: { silent: true },
    onError: (error) => {
      const reason = error instanceof ApiError ? error.details.error : null;
      if (typeof reason === "string")
        toast.failure(
          "Файл не принят, действуют прежние правила",
          `Технические подробности: ${visibleLine(reason)}`,
        );
      else toast.error(error, "Правила не перечитаны");
    },
    onSuccess: async (policy) => {
      client.setQueryData(policyKeys.all, policy);
      if (policy.warnings.length)
        toast.info("Правила перечитаны, есть спорные места", policy.warnings.join("; "));
      else toast.success("Правила перечитаны", `Правил: ${policy.rules.length}`);
      await client.invalidateQueries({ queryKey: auditKeys.all });
    },
  });
}
