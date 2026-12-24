import { afterEach, expect, test } from "vitest";
import { userEvent } from "vitest/browser";

import "./comment-list.css";

afterEach(() => {
  document.body.replaceChildren();
});

test("masks inline spoilers in comments until hovered or focused", async () => {
  document.body.innerHTML = `
    <div data-solid-island="Comment">
      <div class="comment-list__content">
        <span class="heimu"><a href="/post">secret</a></span>
      </div>
    </div>
    <button>Outside</button>
  `;
  const spoiler = document.querySelector(".heimu")!;
  const outside = document.querySelector("button")!;
  await userEvent.hover(outside);
  expect(getComputedStyle(spoiler).filter).toBe("brightness(0)");
  await userEvent.hover(spoiler);
  expect(getComputedStyle(spoiler).filter).toBe("none");
  await userEvent.hover(outside);
  spoiler.querySelector("a")!.focus();
  expect(getComputedStyle(spoiler).filter).toBe("none");
  outside.focus();
  expect(getComputedStyle(spoiler).filter).toBe("brightness(0)");
});
