import { Badge } from "@/shared/ui";
import { intentStatusLabel, intentStatusTone } from "../model/status";
import type { IntentStatus } from "../model/types";

export function IntentStatusBadge({ status }: { status: IntentStatus }) {
  return (
    <Badge tone={intentStatusTone(status)} dot>
      {intentStatusLabel(status)}
    </Badge>
  );
}
