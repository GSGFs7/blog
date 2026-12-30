import { cleanup, render, screen } from "@solidjs/testing-library";
import { afterEach, expect, test, vi } from "vitest";
import { userEvent } from "vitest/browser";

import { oauthSession } from "@/features/auth/session";

import "@/styles/globals.css";

import { CommentInput } from "./CommentInput";

afterEach(() => {
  cleanup();
  window.sessionStorage.clear();
  oauthSession.reset();
  vi.restoreAllMocks();
  document.cookie = "csrftoken=; Max-Age=0; path=/";
});

test("requires explicit verification before posting a comment", async () => {
  document.cookie = "csrftoken=browser-test; path=/";
  const token = "pow-test";
  const onPosted = vi.fn();
  const cancelled = Promise.withResolvers<void>();
  let firstAttempt = true;
  let rateLimited = true;
  const fetchMock = vi.spyOn(globalThis, "fetch").mockImplementation(async (url, options) => {
    switch (url) {
      case "/api/auth/oauth/me":
        return Response.json({ guest_id: "guest", name: "Alice" });
      case "/api/comment/browser/captcha":
        return Response.json({
          mode: "pow",
          authenticated: true,
          allow_comments: true,
          allow_anonymous: false,
          turnstile_site_key: "",
        });
      case "/api/comment/browser/challenge":
        if (firstAttempt) {
          firstAttempt = false;
          const signal = options!.signal!;
          return new Promise<Response>((_, reject) => {
            signal.addEventListener(
              "abort",
              () => {
                cancelled.resolve();
                reject(signal.reason);
              },
              { once: true },
            );
          });
        }
        if (rateLimited) return new Response(null, { status: 429 });
        return Response.json({ token, difficulty: 16, expires_at: Date.now() / 1000 + 120 });
      case "/api/comment/browser/new":
        return Response.json({ id: 1 }, { status: 201 });
      default:
        throw new Error(`Unexpected request ${String(url)}`);
    }
  });

  render(() => <CommentInput postId={2} defaultAvatarUrl="" onPosted={onPosted} />);
  await screen.findByText("Alice");
  const checkbox = await screen.findByRole("checkbox", { name: "I'm not a bot" });
  const submit = screen.getByRole("button", { name: "Submit" });
  const submitArea = submit.parentElement!;
  const editor = screen.getByRole("textbox", { name: "评论内容" });
  const form = submit.closest("form")!;
  const label = checkbox.closest("label")!;
  expect(getComputedStyle(submitArea).borderInlineStartWidth).toBe("1px");
  const initialHeight = form.getBoundingClientRect().height;
  const initialWidth = label.getBoundingClientRect().width;
  await userEvent.fill(editor, "A comment");

  expect(checkbox).not.toBeChecked();
  expect(label).toHaveAttribute("title", "Click to verify");
  expect(submit).toBeEnabled();
  expect(submitArea).not.toHaveAttribute("title");
  const bounds = submit.getBoundingClientRect();
  for (const control of [label, submitArea]) {
    const { top, bottom } = control.getBoundingClientRect();
    expect(top).toBeCloseTo(bounds.top);
    expect(bottom).toBeCloseTo(bounds.bottom);
  }
  expect(document.elementFromPoint(bounds.x + bounds.width / 2, bounds.y + bounds.height / 2)).toBe(
    submit,
  );

  const invalid = vi.fn();
  checkbox.addEventListener("invalid", invalid);
  await userEvent.click(submit);
  expect(invalid).toHaveBeenCalledOnce();
  expect(checkbox).toBeInvalid();
  expect((checkbox as HTMLInputElement).validationMessage).not.toBe("");
  expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  expect(label).toHaveAttribute("data-state", "idle");
  expect(label).toHaveTextContent("I'm not a bot");
  expect(checkbox).toHaveFocus();
  expect(editor).toHaveValue("A comment");
  expect(fetchMock).not.toHaveBeenCalledWith("/api/comment/browser/new", expect.anything());
  expect(fetchMock).not.toHaveBeenCalledWith("/api/comment/browser/challenge", expect.anything());

  await userEvent.click(checkbox);
  expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  await vi.waitFor(() => expect(label).toHaveAttribute("data-state", "verifying"));
  expect(label).not.toHaveAttribute("title");
  expect(label).toHaveTextContent("Verifying…");
  expect(label.getBoundingClientRect().width).toBeLessThan(initialWidth);
  expect(submit.getBoundingClientRect().right).toBeCloseTo(bounds.right);
  expect(checkbox).toBePartiallyChecked();
  expect(checkbox).toHaveAttribute("aria-busy", "true");
  expect(submit).toBeDisabled();
  expect(submitArea).toHaveAttribute("title", "Wait for verification to finish.");
  await userEvent.click(checkbox);
  await cancelled.promise;
  expect(label).toHaveAttribute("data-state", "idle");
  expect(editor).toHaveValue("A comment");

  await userEvent.click(checkbox);
  const error = await screen.findByRole("alert");
  expect(error).toHaveTextContent("Try again soon");
  expect(label).toContainElement(error);
  expect(label).toHaveAttribute("data-state", "error");
  expect(form.getBoundingClientRect().height).toBe(initialHeight);
  expect(submit.getBoundingClientRect().right).toBeCloseTo(bounds.right);
  expect(checkbox).not.toBeChecked();

  rateLimited = false;
  await userEvent.click(checkbox);
  await vi.waitFor(() => expect(submit).toBeEnabled());
  expect(submitArea).not.toHaveAttribute("title");
  expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  expect(checkbox).toBeChecked();
  expect(checkbox).toBeValid();
  expect(label).toHaveAttribute("data-state", "verified");
  expect(label).toHaveTextContent("U'r a human");
  expect(fetchMock).not.toHaveBeenCalledWith("/api/comment/browser/new", expect.anything());

  await userEvent.click(submit);

  await vi.waitFor(() => expect(onPosted).toHaveBeenCalledOnce());
  expect(fetchMock).toHaveBeenCalledWith(
    "/api/comment/browser/new",
    expect.objectContaining({
      headers: expect.objectContaining({ "X-CSRFToken": "browser-test" }),
      body: JSON.stringify({ post_id: 2, content: "A comment", token, nonce: 141180 }),
    }),
  );
  expect(editor).toHaveValue("");
  expect(checkbox).not.toBeChecked();
  expect(submit).toBeEnabled();
  expect(screen.queryByRole("status")).not.toBeInTheDocument();
});

test("keeps the divider and text aligned when verification switches to closed comments", async () => {
  document.cookie = "csrftoken=browser-test; path=/";
  vi.spyOn(globalThis, "fetch")
    .mockResolvedValueOnce(Response.json({ identity_id: 1, name: "Alice" }))
    .mockResolvedValueOnce(
      Response.json({
        mode: "pow",
        authenticated: true,
        allow_comments: true,
        allow_anonymous: false,
      }),
    )
    .mockResolvedValueOnce(Response.json({ code: "comments_disabled" }, { status: 403 }));

  render(() => <CommentInput postId={2} defaultAvatarUrl="" onPosted={vi.fn()} />);
  const label = await screen.findByText("I'm not a bot");
  const submit = screen.getByRole("button", { name: "Submit" });
  const area = submit.parentElement!;
  const divider = area.getBoundingClientRect();
  const textRight = label.getBoundingClientRect().right;
  const color = getComputedStyle(label).color;
  await userEvent.click(label);

  const status = await screen.findByRole("status");
  expect(status).toHaveTextContent("Comments closed");
  expect(getComputedStyle(status).color).toBe(color);
  expect(getComputedStyle(area).borderInlineStartWidth).toBe("1px");
  expect(area.getBoundingClientRect().left).toBeCloseTo(divider.left);
  expect(area.getBoundingClientRect().height).toBeCloseTo(divider.height);
  const padding = parseFloat(getComputedStyle(status).paddingInlineEnd);
  expect(status.getBoundingClientRect().right - padding).toBeCloseTo(textRight);
});

test("hides the divider when Submit is the only action and restores it for errors", async () => {
  vi.spyOn(globalThis, "fetch")
    .mockResolvedValueOnce(Response.json({ identity_id: 1, name: "Alice" }))
    .mockResolvedValueOnce(
      Response.json({
        mode: "none",
        authenticated: true,
        allow_comments: true,
        allow_anonymous: false,
      }),
    );

  render(() => <CommentInput postId={2} defaultAvatarUrl="" onPosted={vi.fn()} />);
  const submit = screen.getByRole("button", { name: "Submit" });
  await vi.waitFor(() => expect(submit).toBeEnabled());
  const area = submit.parentElement!;
  expect(getComputedStyle(area).borderInlineStartWidth).toBe("0px");
  expect(getComputedStyle(area).paddingInlineStart).toBe("0px");

  await userEvent.fill(screen.getByRole("textbox"), "   ");
  await userEvent.click(submit);
  expect(await screen.findByRole("alert")).toHaveTextContent("Enter a comment");
  expect(getComputedStyle(area).borderInlineStartWidth).toBe("1px");
});

test("retries the captcha config in place without posting or losing the draft", async () => {
  const pending = Promise.withResolvers<Response>();
  const fetchMock = vi
    .spyOn(globalThis, "fetch")
    .mockResolvedValueOnce(Response.json({ identity_id: 1, name: "Alice" }))
    .mockRejectedValueOnce(new TypeError("Failed to fetch"))
    .mockReturnValueOnce(pending.promise)
    .mockResolvedValueOnce(
      Response.json({
        mode: "pow",
        authenticated: true,
        allow_comments: true,
        allow_anonymous: false,
      }),
    );

  render(() => <CommentInput postId={2} defaultAvatarUrl="" onPosted={vi.fn()} />);
  const retry = await screen.findByRole("button", { name: "Network error, retry" });
  const submit = screen.getByRole("button", { name: "Submit" });
  const editor = screen.getByRole("textbox");
  await userEvent.fill(editor, "保留草稿");
  expect(submit).toBeDisabled();
  const background = getComputedStyle(retry).backgroundColor;
  await userEvent.hover(retry);
  await vi.waitFor(() => expect(getComputedStyle(retry).backgroundColor).not.toBe(background));
  await userEvent.click(retry);
  expect(retry).toBeDisabled();
  expect(retry).toHaveTextContent("Retrying");
  expect(submit).toBeDisabled();
  pending.reject(new TypeError("Failed to fetch"));
  await vi.waitFor(() => expect(retry).toBeEnabled());
  retry.focus();
  await userEvent.keyboard("{Enter}");
  expect(await screen.findByRole("checkbox")).not.toBeChecked();
  expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  expect(submit).toBeEnabled();
  expect(editor).toHaveValue("保留草稿");
  expect(fetchMock.mock.calls.map(([url]) => url)).toEqual([
    "/api/auth/oauth/me",
    "/api/comment/browser/captcha",
    "/api/comment/browser/captcha",
    "/api/comment/browser/captcha",
  ]);
});
