import { RefreshCw } from "lucide-react";
import { Button } from "@/shared/ui";
import { useReloadPolicies } from "../api/useReloadPolicies";

export function ReloadPoliciesButton() {
  const reload = useReloadPolicies();
  return (
    <Button
      icon={<RefreshCw size={14} aria-hidden />}
      loading={reload.isPending}
      onClick={() => reload.mutate()}
    >
      Перечитать файл
    </Button>
  );
}
