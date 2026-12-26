import { Fragment, type ReactNode } from "react";
import { escapeHidden } from "@/shared/lib";
import styles from "./CodeBlock.module.css";
import { CopyButton } from "./CopyButton";

interface Props {
  code: string;
  copy?: boolean;
  maxHeight?: number;
  label?: string;
}

export function CodeBlock({ code, copy = true, maxHeight, label }: Props) {
  return (
    <div style={{ position: "relative" }}>
      <pre
        className={styles.block}
        style={
          maxHeight ? ({ "--max-height": `${maxHeight}px` } as React.CSSProperties) : undefined
        }
        aria-label={label}
        tabIndex={0}
      >
        {escapeHidden(code)}
      </pre>
      {copy && (
        <span className={styles.copy}>
          <CopyButton text={code} />
        </span>
      )}
    </div>
  );
}

const TOKEN =
  /("(?:\\.|[^"\\])*")(\s*:)?|\b(true|false|null)\b|(-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?)|([{}[\],])/g;

function highlight(json: string): ReactNode[] {
  const out: ReactNode[] = [];
  let last = 0;
  for (const m of json.matchAll(TOKEN)) {
    const at = m.index;
    if (at > last) out.push(json.slice(last, at));
    const [text, str, colon, literal, num, punct] = m;
    if (str !== undefined) {
      out.push(
        <span key={at} className={colon ? styles.key : styles.string}>
          {str}
        </span>,
      );
      if (colon) out.push(colon);
    } else if (literal !== undefined) {
      out.push(
        <span key={at} className={styles.literal}>
          {text}
        </span>,
      );
    } else if (num !== undefined) {
      out.push(
        <span key={at} className={styles.number}>
          {text}
        </span>,
      );
    } else if (punct !== undefined) {
      out.push(
        <span key={at} className={styles.punct}>
          {text}
        </span>,
      );
    }
    last = at + text.length;
  }
  if (last < json.length) out.push(json.slice(last));
  return out;
}

export function JsonView({
  value,
  maxHeight,
  copy = true,
}: {
  value: unknown;
  maxHeight?: number;
  copy?: boolean;
}) {
  const json = escapeHidden(JSON.stringify(value, null, 2) ?? "null");
  return (
    <div style={{ position: "relative" }}>
      <pre
        className={styles.block}
        style={
          maxHeight ? ({ "--max-height": `${maxHeight}px` } as React.CSSProperties) : undefined
        }
        tabIndex={0}
      >
        <Fragment>{highlight(json)}</Fragment>
      </pre>
      {copy && (
        <span className={styles.copy}>
          <CopyButton text={json} />
        </span>
      )}
    </div>
  );
}
