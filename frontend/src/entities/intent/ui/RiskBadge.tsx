import { Badge } from "@/shared/ui";
import { riskLabel, riskTone } from "../model/status";
import type { Intent } from "../model/types";

export function RiskBadge({ risk }: { risk: Intent["risk"] }) {
  const title = risk.factors.length ? risk.factors.join("\n") : undefined;
  return (
    <Badge tone={riskTone(risk.level)} title={title}>
      {riskLabel(risk.level)}
      {risk.score !== null && ` ${risk.score}`}
    </Badge>
  );
}
