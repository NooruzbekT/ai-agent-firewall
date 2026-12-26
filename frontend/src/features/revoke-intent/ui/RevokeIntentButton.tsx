import type { Intent } from "@/entities/intent";
import { Button } from "@/shared/ui";
import { revokesPermission } from "../model/can-revoke";

interface Props {
  intent: Intent;
  onOpen: (intent: Intent) => void;
}

export function RevokeIntentButton({ intent, onOpen }: Props) {
  return (
    <Button onClick={() => onOpen(intent)}>
      {revokesPermission(intent) ? "Отозвать разрешение" : "Остановить повторы"}
    </Button>
  );
}
