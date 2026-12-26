import { KeyValue } from "@/shared/ui";
import type { ActionDescription } from "../model/action";
import { BindingCode } from "./BindingCode";
import { paramItems } from "./param-items";
import { Parties } from "./Parties";
import styles from "./ActionSubject.module.css";

interface Props {
  action: ActionDescription;
  params: Record<string, unknown>;
}

export function ActionSubject({ action, params }: Props) {
  const items = paramItems(params, action.covered);
  return (
    <div className={styles.subject}>
      {action.parties.length > 0 && <Parties parties={action.parties} />}
      {items.length > 0 && <KeyValue items={items} />}
    </div>
  );
}

export function CodeLine({ code }: { code: string }) {
  return (
    <p className={styles.code}>
      Код заявки <BindingCode code={code} /> сверьте с кодом у агента
    </p>
  );
}
