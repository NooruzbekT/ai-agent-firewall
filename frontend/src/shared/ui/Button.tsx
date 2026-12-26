import type { ButtonHTMLAttributes, ReactNode } from "react";
import { Link, type LinkProps } from "react-router";
import { cn } from "@/shared/lib";
import styles from "./Button.module.css";
import { Spinner } from "./Spinner";

type Variant = "primary" | "secondary" | "ghost" | "allow" | "deny" | "rollback";
type Size = "small" | "medium" | "large";

interface Look {
  variant?: Variant;
  size?: Size;
  iconOnly?: boolean;
  className?: string;
}

function lookOf({ variant = "secondary", size = "medium", iconOnly, className }: Look): string {
  return cn(
    styles.button,
    styles[variant],
    size !== "medium" && styles[size],
    iconOnly && styles.icon,
    className,
  );
}

interface Props extends Look, ButtonHTMLAttributes<HTMLButtonElement> {
  loading?: boolean;
  icon?: ReactNode;
}

/**
 * `aria-disabled` оставляет кнопку в обходе Tab: причину читают через `aria-describedby`. На время
 * запроса кнопка тоже не `disabled`, иначе браузер снял бы с неё фокус.
 */
export function Button({
  variant,
  size,
  iconOnly,
  className,
  loading = false,
  icon,
  children,
  disabled,
  onClick,
  type = "button",
  ...rest
}: Props) {
  const blocked = loading || rest["aria-disabled"] === true || rest["aria-disabled"] === "true";
  return (
    <button
      type={type}
      className={lookOf({ variant, size, iconOnly, className })}
      disabled={disabled}
      aria-busy={loading || undefined}
      onClick={blocked ? (event) => event.preventDefault() : onClick}
      {...rest}
    >
      {loading ? <Spinner size={14} /> : icon}
      {children}
    </button>
  );
}

export function LinkButton({ variant, size, className, ...rest }: Look & LinkProps) {
  return <Link className={lookOf({ variant, size, className })} viewTransition {...rest} />;
}
