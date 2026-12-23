import { cn } from "@/shared/lib";
import styles from "./BindingCode.module.css";

/** Код связки (CIBA): человек сверяет его с тем, что показал агент, прежде чем одобрить. */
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
      title="Код связки"
      aria-label={`Код связки ${code}`}
    >
      {code}
    </span>
  );
}
