import { useEffect, useRef, type RefObject } from "react";

/** Для ответа, который пришёл после закрытия экрана: показать его в диалоге уже нельзя. */
export function useMounted(): RefObject<boolean> {
  const mounted = useRef(false);
  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
    };
  }, []);
  return mounted;
}
