import { render, screen } from "@testing-library/react";
import { expect, it } from "vitest";
import { Markdown } from "./Markdown";

it("не строит из ответа модели ни ссылок, ни картинок, ни разметки", () => {
  const { container } = render(
    <Markdown
      text={
        "![отчёт](http://evil.test/p.png) [заявка](http://evil.test/a) http://evil.test/b\n\n<img src=x onerror=alert(1)><script>1</script>"
      }
    />,
  );
  expect(container.querySelector("img, a, script")).toBeNull();
  expect(container).toHaveTextContent("[картинка: отчёт (http://evil.test/p.png)]");
  expect(container).toHaveTextContent("заявка (http://evil.test/a)");
});

it("разбирает списки и таблицы", () => {
  render(<Markdown text={"- раз\n- два\n\n| Счёт | Было |\n|---|---|\n| A | 1 |"} />);
  expect(screen.getAllByRole("listitem")).toHaveLength(2);
  expect(screen.getByRole("cell", { name: "A" })).toBeInTheDocument();
});
