import type { ReactNode, TableHTMLAttributes } from "react";
import { cn } from "@/shared/lib";
import styles from "./Table.module.css";

export function Table({
  className,
  children,
  ...rest
}: TableHTMLAttributes<HTMLTableElement> & { children: ReactNode }) {
  return (
    <div className={styles.wrap}>
      <table className={cn(styles.table, className)} {...rest}>
        {children}
      </table>
    </div>
  );
}

export const numCell = styles.num;
