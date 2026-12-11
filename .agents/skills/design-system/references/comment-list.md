# Comment list

The comment list sits directly on `--color-canvas` without outer cards, balancing wide `max-w-5xl` rows with a vertical author column on the left, a bold divider, and a large low-contrast floor index on the top-right.

## Section heading

- Keep the `Comment` heading overlapping the horizontal rule (`-translate-y-4/7`)—this is intentional editorial styling, not a layout bug.
- Display the loaded comment count beside the heading at the same `text-2xl` size, separated by a muted middot (`Comment · N` using `--color-fg-muted`).

## Grouping and sticky author column

- Group consecutive comments from the same visitor (`guest_id`, `guest_name`, and `avatar` match, with non-empty `guest_id`) into one `.comment-list__group` so repeated avatars collapse into one.
- Render the author's vertical avatar and single-line truncated name (`--font-ui`, `0.8125rem`, `--color-fg-strong`) in a fixed `6rem` left column.
- Keep the author column visible through long comments or multi-comment groups with `position: sticky; top: calc(var(--layout-nav-height) + 1rem)` and `align-self: flex-start`, so it scrolls out naturally with the bottom of its group.

## Dividers, content, and metadata

- Use line weight to separate structural hierarchy: a `3px solid var(--color-border)` vertical divider joins the author column to the entries column; `1px solid var(--color-border-subtle)` separates distinct author groups; a softer `65%` `--color-border-subtle` rule separates consecutive entries inside the same group.
- Keep prose as the primary visual focus (`--font-sans`, `1rem`, `line-height: 1.65`, `--color-fg`). Do not place long timestamps above short comments where they overpower one-word replies.
- Anchor the timestamp (`--font-mono`, `0.75rem`, `--color-fg-muted`, `opacity: 0.72` lifting to `1` on entry hover) out of normal flow at the bottom-left inside the vertical divider's height (`position: absolute; inset-inline-start: 0; inset-block-end: 0`), with `padding-bottom: 1.5rem` on `.comment-list__entry` so short comments stay centered against the avatar and long comments never collide with the timestamp.
- Pin the floor number (`#1`, `#2`, …) to the top-right (`align-self: flex-start`) as a large low-contrast `tabular-nums` watermark (`--font-mono`, `clamp(2rem, 4vw, 2.75rem)`, `32%` `--color-fg-muted` lifting to `52%` on hover, `user-select: none`).

[Comment island](../../../../web/typescript/features/comment/Comment.island.tsx) · [Comment list](../../../../web/typescript/features/comment/CommentList.tsx) · [List styles](../../../../web/typescript/features/comment/comment-list.css) · [Avatar styles](../../../../web/typescript/features/comment/comment-avatar.css)
