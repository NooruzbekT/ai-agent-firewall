import { Badge } from "@/shared/ui";
import { runStatusLabel, runStatusTone } from "../model/status";
import type { RunStatus } from "../model/types";

export function RunStatusBadge({ status }: { status: RunStatus }) {
  return (
    <Badge tone={runStatusTone(status)} dot>
      {runStatusLabel(status)}
    </Badge>
  );
}
