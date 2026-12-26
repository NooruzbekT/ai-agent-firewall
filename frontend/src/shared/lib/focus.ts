/** Фокус на заголовок страницы, когда кнопки, с которой начали, уже нет. */
export function focusPageTitle(): void {
  document.querySelector<HTMLElement>("main h1")?.focus({ preventScroll: true });
}
