import { fireEvent, render, screen } from "@solidjs/testing-library";
import { afterEach, expect, test, vi } from "vitest";

import { Comment } from "./Comment.island";
import { readCommentDraft, writeCommentDraft } from "./composer/draft";

afterEach(() => {
  window.sessionStorage.clear();
});

vi.mock("./composer/CommentInput", () => ({
  CommentInput: (props: {
    onPosted: (repliedRootId?: number | null) => void;
    replyTarget?: { id: number; rootId: number; floorLabel: string; guestName: string } | null;
    onCancelReply?: () => void;
  }) => (
    <div>
      {props.replyTarget && (
        <div data-testid="reply-bar">
          回复 {props.replyTarget.guestName} ({props.replyTarget.floorLabel})
          <button type="button" onClick={() => props.onCancelReply?.()}>
            Cancel reply
          </button>
        </div>
      )}
      <button onClick={() => props.onPosted(props.replyTarget?.rootId ?? null)}>
        Post comment
      </button>
    </div>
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
    expect(screen.queryByText("暂无评论")).toBeNull();

    fireEvent.click(screen.getByRole("button", { name: "Post comment" }));

    expect(await screen.findByText("New comment")).toBeInTheDocument();
    expect(screen.getByText("1")).toHaveAttribute("title", "共 1 条评论（1 条主评论，0 条回复）");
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

test("hides the list when the comment endpoint returns an HTTP error", async () => {
  const fetchMock = vi
    .spyOn(globalThis, "fetch")
    .mockResolvedValue(Response.json({ message: "Post not found" }, { status: 404 }));
  const log = vi.spyOn(console, "error").mockImplementation(() => {});

  try {
    render(() => <Comment id={7} />);

    expect(await screen.findByText("0")).toBeInTheDocument();
    expect(screen.queryByText("暂无评论")).toBeNull();
    expect(log).toHaveBeenCalledWith("[Comment]: fetch error", 404);
  } finally {
    fetchMock.mockRestore();
    log.mockRestore();
  }
});

test("selects floor number to reply and auto-expands collapsed thread after posting", async () => {
  const baseComments = [
    {
      id: 1,
      content: "<p>Root</p>",
      post_id: 7,
      root_id: null,
      reply_to_id: null,
      reply_to_name: null,
      author_key: "a",
      guest_name: "GSGFs7",
      is_anonymous: false,
      created_at: "2026-12-24T12:00:00Z",
      updated_at: "2026-12-24T12:00:00Z",
      avatar: "",
    },
    ...[1, 2, 3, 4].map((index) => ({
      id: index + 1,
      content: `<p>Reply ${index}</p>`,
      post_id: 7,
      root_id: 1,
      reply_to_id: 1,
      reply_to_name: "GSGFs7",
      author_key: `k-${index}`,
      guest_name: `U${index}`,
      is_anonymous: false,
      created_at: `2026-12-24T12:0${index}:00Z`,
      updated_at: `2026-12-24T12:0${index}:00Z`,
      avatar: "",
    })),
  ];
  const updatedComments = [
    ...baseComments,
    {
      id: 6,
      content: "<p>Reply 5</p>",
      post_id: 7,
      root_id: 1,
      reply_to_id: 1,
      reply_to_name: "GSGFs7",
      author_key: "k-5",
      guest_name: "U5",
      is_anonymous: false,
      created_at: "2026-12-24T12:05:00Z",
      updated_at: "2026-12-24T12:05:00Z",
      avatar: "",
    },
  ];
  const fetchMock = vi
    .spyOn(globalThis, "fetch")
    .mockResolvedValueOnce(Response.json({ comments: baseComments }))
    .mockResolvedValueOnce(Response.json({ comments: updatedComments }));

  try {
    render(() => <Comment id={7} />);

    expect(await screen.findByText("5")).toHaveAttribute(
      "title",
      "共 5 条评论（1 条主评论，4 条回复）",
    );
    expect(screen.queryByText("Reply 4")).not.toBeInTheDocument();

    const root = screen.getByRole("button", { name: "回复 GSGFs7 (#1)" });
    const reply = screen.getByRole("button", { name: "回复 U1 (#1.1)" });
    fireEvent.click(root);
    expect(await screen.findByTestId("reply-bar")).toHaveTextContent("回复 GSGFs7 (#1)");
    fireEvent.click(reply);
    expect(await screen.findByText("回复 U1 (#1.1)")).toBeInTheDocument();
    expect(reply).toHaveAttribute("data-state", "active");
    fireEvent.click(reply);
    await vi.waitFor(() => expect(screen.queryByTestId("reply-bar")).not.toBeInTheDocument());
    expect(reply).not.toHaveAttribute("data-state", "active");

    fireEvent.click(root);
    expect(await screen.findByTestId("reply-bar")).toHaveTextContent("回复 GSGFs7 (#1)");

    fireEvent.click(screen.getByRole("button", { name: "Post comment" }));

    expect(await screen.findByText("Reply 5")).toBeInTheDocument();
    expect(screen.getByText("Reply 4")).toBeInTheDocument();
    expect(screen.queryByTestId("reply-bar")).not.toBeInTheDocument();
    expect(screen.getByText("6")).toBeInTheDocument();
  } finally {
    fetchMock.mockRestore();
  }
});

test("excludes deleted tombstone root from visible comment count", async () => {
  const fetchMock = vi.spyOn(globalThis, "fetch").mockResolvedValueOnce(
    Response.json({
      comments: [
        {
          id: 1,
          content: "",
          post_id: 7,
          root_id: null,
          reply_to_id: null,
          reply_to_name: null,
          author_key: null,
          guest_name: "",
          is_anonymous: true,
          is_deleted: true,
          created_at: "2026-12-24T12:00:00Z",
          updated_at: "2026-12-24T12:00:00Z",
          avatar: "",
        },
        {
          id: 2,
          content: "<p>Reply</p>",
          post_id: 7,
          root_id: 1,
          reply_to_id: null,
          reply_to_name: null,
          author_key: "reply-key",
          guest_name: "Alice",
          is_anonymous: false,
          is_deleted: false,
          created_at: "2026-12-24T12:01:00Z",
          updated_at: "2026-12-24T12:01:00Z",
          avatar: "",
        },
      ],
    }),
  );

  try {
    render(() => <Comment id={7} />);
    expect(await screen.findByText("1")).toHaveAttribute(
      "title",
      "共 1 条评论（0 条主评论，1 条回复）",
    );
    expect(screen.getByText("该评论已删除")).toBeInTheDocument();
    expect(screen.getByText("Reply")).toBeInTheDocument();
  } finally {
    fetchMock.mockRestore();
  }
});

test("renders #comments anchor, restores valid reply target, and clears stale target while keeping draft", async () => {
  writeCommentDraft(7, {
    content: "草稿正文",
    replyTarget: { id: 2, rootId: 1, floorLabel: "#9.9", guestName: "OldName" },
  });
  const fetchMock = vi.spyOn(globalThis, "fetch").mockResolvedValueOnce(
    Response.json({
      comments: [
        {
          id: 1,
          content: "<p>Root</p>",
          post_id: 7,
          root_id: null,
          reply_to_id: null,
          reply_to_name: null,
          author_key: "a",
          guest_name: "Alice",
          is_anonymous: false,
          created_at: "2026-12-24T12:00:00Z",
          updated_at: "2026-12-24T12:00:00Z",
          avatar: "",
        },
        {
          id: 2,
          content: "<p>Reply</p>",
          post_id: 7,
          root_id: 1,
          reply_to_id: 1,
          reply_to_name: "Alice",
          author_key: "b",
          guest_name: "Bob",
          is_anonymous: false,
          created_at: "2026-12-24T12:01:00Z",
          updated_at: "2026-12-24T12:01:00Z",
          avatar: "",
        },
      ],
    }),
  );

  try {
    const { container, unmount } = render(() => <Comment id={7} />);
    expect(container.querySelector("#comments")).not.toBeNull();
    expect(await screen.findByTestId("reply-bar")).toHaveTextContent("回复 OldName (#9.9)");
    await vi.waitFor(() =>
      expect(screen.getByTestId("reply-bar")).toHaveTextContent("回复 Bob (#1.1)"),
    );
    expect(readCommentDraft(7)).toEqual({
      content: "草稿正文",
      replyTarget: { id: 2, rootId: 1, floorLabel: "#1.1", guestName: "Bob" },
    });
    unmount();

    writeCommentDraft(8, {
      content: "保留正文",
      replyTarget: { id: 999, rootId: 999, floorLabel: "#3", guestName: "Gone" },
    });
    fetchMock.mockResolvedValueOnce(Response.json({ comments: [] }));

    render(() => <Comment id={8} />);
    await screen.findByText("0");
    await vi.waitFor(() => expect(screen.queryByTestId("reply-bar")).not.toBeInTheDocument());
    expect(readCommentDraft(8)).toEqual({ content: "保留正文", replyTarget: null });
  } finally {
    fetchMock.mockRestore();
  }
});
