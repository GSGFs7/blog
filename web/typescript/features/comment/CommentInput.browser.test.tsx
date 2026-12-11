import { cleanup, render, screen } from "@solidjs/testing-library";
import { afterEach, expect, test, vi } from "vitest";
import { userEvent } from "vitest/browser";

import { oauthSession } from "@/features/auth/session";

import { CommentInput } from "./CommentInput";
import { solveCommentChallenge } from "./pow";

afterEach(() => {
  cleanup();
  oauthSession.reset();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  document.cookie = "csrftoken=; Max-Age=0; path=/";
});

test("finds the Python-compatible nonce when WebAssembly is unavailable inside the worker", async () => {
  const NativeWorker = Worker;
  vi.stubGlobal(
    "Worker",
    class extends NativeWorker {
      private readonly bootstrap: string;

      constructor(url: string | URL, options?: WorkerOptions) {
        const workerUrl = new URL(url, location.href).href;
        const bootstrap = URL.createObjectURL(
          new Blob([`import ${JSON.stringify(workerUrl)}; globalThis.WebAssembly = undefined;`], {
            type: "text/javascript",
          }),
        );
        super(bootstrap, options);
        this.bootstrap = bootstrap;
      }

      terminate() {
        super.terminate();
        URL.revokeObjectURL(this.bootstrap);
      }
    },
  );

  await expect(
    solveCommentChallenge(
      { token: "pow-test".repeat(35), difficulty: 20, expires_at: Date.now() / 1000 + 120 },
      new AbortController().signal,
    ),
  ).resolves.toBe(140533);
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
        return Response.json({ mode: "pow" });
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
  const separator = label.parentElement!;
  const initialHeight = form.getBoundingClientRect().height;
  const initialWidth = label.getBoundingClientRect().width;
  await userEvent.fill(editor, "A comment");

  expect(checkbox).not.toBeChecked();
  expect(label).toHaveAttribute("title", "Click to verify");
  expect(submit).toBeDisabled();
  expect(submitArea).toHaveAttribute("title", "Complete the bot check first.");
  const bounds = submit.getBoundingClientRect();
  for (const control of [label, separator]) {
    const { top, bottom } = control.getBoundingClientRect();
    expect(top).toBeCloseTo(bounds.top);
    expect(bottom).toBeCloseTo(bounds.bottom);
  }
  expect(document.elementFromPoint(bounds.x + bounds.width / 2, bounds.y + bounds.height / 2)).toBe(
    submitArea,
  );
  expect(fetchMock).not.toHaveBeenCalledWith("/api/comment/browser/challenge", expect.anything());

  await userEvent.click(screen.getByText("I'm not a bot"));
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
  expect(submit).toBeDisabled();
  expect(screen.queryByRole("status")).not.toBeInTheDocument();
});
