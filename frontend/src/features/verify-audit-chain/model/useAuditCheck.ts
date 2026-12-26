import { useQuery } from "@tanstack/react-query";
import type { AuditVerification } from "@/entities/audit-event";
import { summaryQueries } from "@/entities/summary";
import type { GatewaySchema } from "@/shared/api";
import { useVerifyAuditChain } from "../api/useVerifyAuditChain";

export interface AuditCheckState {
  valid: boolean | null;
  verifiedAt: string | null;
  problem: GatewaySchema["AuditProblem"] | null;
  result: AuditVerification | null;
  pending: boolean;
  run: () => void;
}

function problemOf(result: AuditVerification): AuditCheckState["problem"] {
  if (result.valid) return null;
  if (result.anchor_mismatch) return "anchor";
  return result.state_mismatches.length > 0 ? "state" : "chain";
}

/** Итог проверки по кнопке точнее сводки: в нём номер записи и список расхождений. */
export function useAuditCheck(): AuditCheckState {
  const { data: summary } = useQuery(summaryQueries.summary());
  const verify = useVerifyAuditChain();
  const result = verify.data ?? null;
  const outdated = result !== null && summary && result.valid !== summary.audit_valid;
  const actual = outdated ? null : result;
  return {
    valid: actual?.valid ?? summary?.audit_valid ?? null,
    verifiedAt: summary?.audit_verified_at ?? null,
    problem: actual ? problemOf(actual) : (summary?.audit_problem ?? null),
    result: actual,
    pending: verify.isPending,
    run: () => verify.mutate(),
  };
}
