# Comment list

The comment list sits directly on `--color-canvas` without outer cards, balancing wide `max-w-5xl` rows with a vertical author column on the left, a bold divider, and a large low-contrast floor index on the top-right.

## Section heading

- Keep the `Comment` heading overlapping the horizontal rule (`-translate-y-4/7`)—this is intentional editorial styling, not a layout bug.
- Display the loaded comment count beside the heading at the same `text-2xl` size, separated by a muted middot (`Comment · N` using `--color-fg-muted`).

## Grouping and sticky author column

- Group consecutive root comments from the same visitor (`author_key`, `guest_name`, and `avatar` match, with non-empty `author_key`) into one `.comment-list__group` so repeated avatars collapse into one.
- **Interruptible grouping for threaded replies**: when a root comment has replies, it closes the current `.comment-list__thread` so the next root comment starts a fresh group even if written by the same author. Consecutive replies by the same author inside `.comment-list__replies` reuse the same vertical-avatar grouping with smaller `32px` avatars (`size="sm"`), narrower left rail (`5rem` desktop / `4rem` mobile), and a lighter `2px` vertical divider.
- Render the author's vertical avatar and single-line truncated name (`--font-ui`, `0.8125rem`, `--color-fg-strong`) in a fixed `6rem` desktop left column (`4.75rem` mobile).
- Keep the author column visible through long comments or multi-comment groups with `position: sticky; top: calc(var(--layout-nav-height) + 1rem)` and `align-self: flex-start`, so it scrolls out naturally with the bottom of its root group without floating past sub-replies.

## Dividers, content, and metadata

- Use line weight to separate structural hierarchy: a `3px solid var(--color-border)` vertical divider joins the root author column to its entries; a `2px` softened divider (`65%` `--color-border`) joins reply authors to reply entries; full-width `1px solid var(--color-border-subtle)` separates distinct `.comment-list__thread` blocks (never between a root comment and its own replies); a softer `65%` `--color-border-subtle` rule separates consecutive entries inside the same group or distinct reply authors inside `.comment-list__replies`.
- Keep prose as the primary visual focus (`--font-sans`, `1rem` below `48rem` and `1.125rem` at `48rem` and above, `line-height: 1.65`, `--color-fg`), even inside sub-replies so WenKai remains crisp. When a sub-reply targets another sub-reply, show a compact `reply @Name #N.M` line (`--font-ui`, `0.75rem`, `--color-fg-muted`) above the prose (falling back to `匿名用户` when the target has no name).
- Collapse sub-reply lists with more than 3 replies by default, showing a ghost toggle button (`展开其余 N 条回复` / `收起回复`) aligned to the reply spine. Auto-expand a thread after the visitor posts a new reply to it.
- Anchor the timestamp (`--font-mono`, `0.75rem`, `--color-fg-muted`, `opacity: 0.72` lifting to `1` on entry hover) out of normal flow at the bottom-left inside the vertical divider's height (`position: absolute; inset-inline-start: 0; inset-block-end: 0`), with `padding-bottom: 1.5rem` on `.comment-list__entry` so short comments stay centered against the avatar and long comments never collide with the timestamp.
- Pin clickable floor buttons (`#1`, `#2`, … for roots at `clamp(2rem, 4vw, 2.75rem)`; `#1.1`, `#1.2`, … for replies at `clamp(1.25rem, 2.4vw, 1.5rem)`) to the top-right (`align-self: flex-start`) as low-contrast `tabular-nums` watermarks (`--font-mono`, `user-select: none`). Hover brightens the muted floor number. Only the selected floor uses `--color-accent`. Clicking it again cancels the reply, even when signed out.

[Comment island](../../../../web/typescript/features/comment/Comment.island.tsx) · [Comment list](../../../../web/typescript/features/comment/list/CommentList.tsx) · [List styles](../../../../web/typescript/features/comment/list/comment-list.css) · [Avatar styles](../../../../web/typescript/features/comment/comment-avatar.css)
