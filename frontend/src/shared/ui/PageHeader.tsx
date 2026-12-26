import type { ReactNode } from "react";
import { useDocumentTitle } from "@/shared/lib";
import styles from "./PageHeader.module.css";

interface Props {
  title: string;
  description?: ReactNode;
  actions?: ReactNode;
}

export function PageHeader({ title, description, actions }: Props) {
  useDocumentTitle(title);
  return (
    <header className={styles.header}>
      <div className={styles.text}>
        <h1 tabIndex={-1}>{title}</h1>
        {description && <p className={styles.description}>{description}</p>}
      </div>
      {actions && <div className={styles.actions}>{actions}</div>}
    </header>
  );
}
