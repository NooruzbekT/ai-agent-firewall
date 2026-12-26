import type { ReactNode } from "react";
import ReactMarkdown, { type Components } from "react-markdown";
import remarkGfm from "remark-gfm";
import { visibleText } from "@/shared/lib";
import styles from "./Markdown.module.css";

function Heading({ children }: { children?: ReactNode }) {
  return <h4>{children}</h4>;
}

// Ответ модели не уводит оператора наружу и ничего не загружает: адреса остаются текстом.
const COMPONENTS: Components = {
  h1: Heading,
  h2: Heading,
  h3: Heading,
  h4: Heading,
  h5: Heading,
  h6: Heading,
  a: ({ href, children }) => (
    <span>
      {children}
      {href && href !== children && !href.startsWith("#") && <> ({href})</>}
    </span>
  ),
  img: ({ src, alt }) => (
    <span>
      [картинка{alt && `: ${alt}`}
      {typeof src === "string" && src && ` (${src})`}]
    </span>
  ),
  table: ({ children }) => (
    <div className={styles.table}>
      <table>{children}</table>
    </div>
  ),
};

export function Markdown({ text }: { text: string }) {
  return (
    <div className={styles.markdown}>
      <ReactMarkdown
        remarkPlugins={[remarkGfm]}
        remarkRehypeOptions={{ footnoteLabel: "Сноски" }}
        components={COMPONENTS}
        urlTransform={(url) => url}
        skipHtml
      >
        {visibleText(text)}
      </ReactMarkdown>
    </div>
  );
}
