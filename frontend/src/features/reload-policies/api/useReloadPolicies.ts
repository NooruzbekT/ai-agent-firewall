import { useMutation, useQueryClient } from "@tanstack/react-query";
import { auditKeys } from "@/entities/audit-event";
import { policyKeys } from "@/entities/policy";
import { gateway, unwrap } from "@/shared/api";
import { toast } from "@/shared/ui";

export function useReloadPolicies() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: () => unwrap(gateway.POST("/admin/policies/reload")),
    meta: { errorTitle: "Политика не перечитана" },
    onSuccess: async (policy) => {
      client.setQueryData(policyKeys.all, policy);
      if (policy.warnings.length)
        toast.info("Политика перечитана с предупреждениями", policy.warnings.join("; "));
      else toast.success("Политика перечитана", `Правил: ${policy.rules.length}`);
      await client.invalidateQueries({ queryKey: auditKeys.all });
    },
  });
}
