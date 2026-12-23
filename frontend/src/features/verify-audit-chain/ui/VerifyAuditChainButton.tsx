import { ShieldCheck } from "lucide-react";
import { formatInt } from "@/shared/lib";
import { Button, Stamp } from "@/shared/ui";
import { useVerifyAuditChain } from "../api/useVerifyAuditChain";
import styles from "./VerifyAuditChain.module.css";

export function VerifyAuditChainButton() {
  const verify = useVerifyAuditChain();
  const result = verify.data;
  return (
    <div className={styles.wrap}>
      {result && (
        <span className={styles.wrap} role="status">
          <Stamp key={verify.submittedAt} tone={result.valid ? "allow" : "deny"} fresh>
            {result.valid ? "Цепочка цела" : "Цепочка нарушена"}
          </Stamp>
          <span className={styles.detail}>
            {result.valid
              ? `проверено записей: ${formatInt(result.checked)}`
              : result.anchor_mismatch
                ? "якорь не совпадает: журнал обрезан или подменён"
                : `разрыв на записи ${result.broken_at ?? "?"}`}
          </span>
        </span>
      )}
      <Button
        icon={<ShieldCheck size={15} />}
        loading={verify.isPending}
        onClick={() => verify.mutate()}
      >
        Проверить всю цепочку
      </Button>
    </div>
  );
}
