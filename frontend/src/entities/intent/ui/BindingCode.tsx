import { cn } from "@/shared/lib";
import styles from "./BindingCode.module.css";

/** `binding_message` из CIBA: оператор сверяет код с тем, что показал агент. */
export function BindingCode({
  code,
  size = "medium",
}: {
  code: string;
  size?: "medium" | "large";
}) {
  return (
    <span
      className={cn(styles.code, size === "large" && styles.large)}
      role="img"
      aria-label={`Код заявки ${code}`}
    >
      {code}
    </span>
  );
}
