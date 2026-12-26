import {
  useEffectEvent,
  useId,
  useLayoutEffect,
  useRef,
  type ReactNode,
  type RefObject,
} from "react";
import { focusPageTitle } from "@/shared/lib";
import styles from "./Modal.module.css";

interface Props {
  open: boolean;
  onClose: () => void;
  title: ReactNode;
  footer?: ReactNode;
  children: ReactNode;
  /** true в момент закрытия: кнопка, открывшая диалог, сейчас исчезнет. */
  openerGone?: RefObject<boolean>;
}

export function Modal({ open, onClose, title, footer, children, openerGone }: Props) {
  const ref = useRef<HTMLDialogElement>(null);
  const titleRef = useRef<HTMLHeadingElement>(null);
  const titleId = useId();

  const returnFocus = useEffectEvent((opener: Element | null) => {
    if (!openerGone?.current && opener instanceof HTMLElement && opener.isConnected) {
      opener.focus();
    } else {
      focusPageTitle();
    }
  });

  useLayoutEffect(() => {
    const dialog = ref.current;
    if (!open || !dialog) return;
    const opener = document.activeElement;
    dialog.showModal();
    // Фокус на заголовке: диалог читают с начала, а Enter ничего не решает.
    titleRef.current?.focus();
    return () => {
      dialog.close();
      returnFocus(opener);
    };
  }, [open]);

  // Кнопка с фокусом могла исчезнуть вместе с прежним состоянием диалога.
  useLayoutEffect(() => {
    if (open && !ref.current?.contains(document.activeElement)) titleRef.current?.focus();
  });

  return (
    <dialog
      ref={ref}
      className={styles.dialog}
      aria-labelledby={titleId}
      onCancel={(event) => {
        if (event.target !== event.currentTarget) return;
        event.preventDefault();
        onClose();
      }}
      // Второй Escape подряд браузер не даёт отменить и закрывает диалог сам.
      onClose={(event) => {
        if (open && !event.currentTarget.open) onClose();
      }}
      onClick={(event) => {
        if (event.target === event.currentTarget) onClose();
      }}
    >
      {open && (
        <>
          <div className={styles.body}>
            <h2 id={titleId} ref={titleRef} tabIndex={-1} className={styles.title}>
              {title}
            </h2>
            {children}
          </div>
          {footer && <footer className={styles.footer}>{footer}</footer>}
        </>
      )}
    </dialog>
  );
}
