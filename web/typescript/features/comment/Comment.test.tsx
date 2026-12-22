import { fireEvent, render, screen } from "@solidjs/testing-library";
import { expect, test, vi } from "vitest";

import { Comment } from "./Comment.island";

vi.mock("./CommentInput", () => ({
  CommentInput: (props: { onPosted: () => void }) => (
    <button onClick={() => props.onPosted()}>Post comment</button>
  ),
}));

test("renders the title while loading and updates the count and list after posting", async () => {
  const comment = {
    id: 1,
    content: "<p>New comment</p>",
    post_id: 7,
    author_key: null,
    guest_name: "Alice",
    is_anonymous: true,
    created_at: "2026-11-27T00:00:00Z",
    updated_at: "2026-11-27T00:00:00Z",
    avatar: "",
  };
  const initial = Promise.withResolvers<Response>();
  const fetchMock = vi
    .spyOn(globalThis, "fetch")
    .mockReturnValueOnce(initial.promise)
    .mockResolvedValueOnce(Response.json({ comments: [comment] }));

  try {
    const { unmount } = render(() => <Comment id={7} />);

    expect(screen.getByText("Comment")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Post comment" })).toBeInTheDocument();
    expect(screen.queryByText("0")).toBeNull();
    expect(screen.queryByText("暂无评论")).toBeNull();

    initial.resolve(Response.json({ comments: [] }));
    expect(await screen.findByText("0")).toBeInTheDocument();
    expect(screen.getByText("暂无评论")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Post comment" }));

    expect(await screen.findByText("New comment")).toBeInTheDocument();
    expect(screen.getByText("1")).toBeInTheDocument();
    expect(screen.queryByText("0")).toBeNull();
    expect(fetchMock).toHaveBeenCalledTimes(2);
    expect(fetchMock).toHaveBeenLastCalledWith("/api/comment/post/7/all", {
      signal: expect.any(AbortSignal),
    });
    const signal = fetchMock.mock.lastCall?.[1]?.signal;
    expect(signal?.aborted).toBe(false);

    unmount();
    expect(signal?.aborted).toBe(true);
  } finally {
    fetchMock.mockRestore();
  }
});

test("shows the empty state when the comment endpoint returns an HTTP error", async () => {
  const fetchMock = vi
    .spyOn(globalThis, "fetch")
    .mockResolvedValue(Response.json({ message: "Post not found" }, { status: 404 }));
  const log = vi.spyOn(console, "error").mockImplementation(() => {});

  try {
    render(() => <Comment id={7} />);

    expect(await screen.findByText("暂无评论")).toBeInTheDocument();
    expect(screen.getByText("0")).toBeInTheDocument();
    expect(log).toHaveBeenCalledWith("[Comment]: fetch error", 404);
  } finally {
    fetchMock.mockRestore();
    log.mockRestore();
  }
});
