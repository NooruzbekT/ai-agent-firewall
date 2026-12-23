import { Badge } from "@/shared/ui";
import { operationStatusLabel, operationStatusTone } from "../model/status";
import type { OperationStatus } from "../model/types";

export function OperationStatusBadge({ status }: { status: OperationStatus }) {
  return (
    <Badge tone={operationStatusTone(status)} dot>
      {operationStatusLabel(status)}
    </Badge>
  );
}
