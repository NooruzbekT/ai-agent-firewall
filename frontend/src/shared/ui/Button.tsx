import type { ButtonHTMLAttributes, ReactNode } from "react";
import { cn } from "@/shared/lib";
import styles from "./Button.module.css";
import { Spinner } from "./Spinner";

type Variant = "primary" | "secondary" | "ghost" | "allow" | "deny" | "rollback";

interface Props extends ButtonHTMLAttributes<HTMLButtonElement> {
  variant?: Variant;
  size?: "small" | "medium" | "large";
  loading?: boolean;
  icon?: ReactNode;
  iconOnly?: boolean;
}

export function Button({
  variant = "secondary",
  size = "medium",
  loading = false,
  icon,
  iconOnly = false,
  className,
  children,
  disabled,
  type = "button",
  ...rest
}: Props) {
  return (
    <button
      type={type}
      className={cn(
        styles.button,
        styles[variant],
        size !== "medium" && styles[size],
        iconOnly && styles.icon,
        className,
      )}
      disabled={disabled || loading}
      aria-busy={loading || undefined}
      {...rest}
    >
      {loading ? <Spinner size={14} /> : icon}
      {children}
    </button>
  );
}
