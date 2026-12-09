# Comment composer

The comment composer follows the article's reading typography and surface while keeping identity and actions in a compact toolbar.

## Editor and frame

- Use one rounded frame for the textarea and toolbar, with a subtle divider between them. Match the article card's translucent gray border. When the textarea has visible focus, highlight the frame with `--color-fg-muted` border and 1px outline around the whole composer.
- Use the reading font for comment text and placeholder copy. The composer uses 16px below `48rem` and 18px at `48rem` and above. The toolbar uses the UI font at 14px.
- Disable the textarea and show `发表评论前请先登录` in the placeholder when the visitor is signed out. Keep the textarea's accessible name independent of its placeholder.

## Toolbar

- Put the avatar and name on the left. While session state is loading, render a non-interactive container with `role="status"` and a reduced-motion-aware avatar pulse. For a signed-out visitor, pair the site's default avatar image with `未登录` and make the group the login link. Dim the link text on hover with `--color-fg-muted`, matching the site footer. Truncate long names so the primary action stays visible.
- Reserve a column immediately before `Submit` for human verification. The column uses the smaller of `9rem` and 30% of the toolbar's available width. It stays empty until verification is integrated.
- Match the login page's admin action with a blue-500 fill, white text, and a blue-400 hover fill when enabled. The comment button has an 84px minimum width, a 36px minimum height, and an 8px radius. Use reduced opacity and the `not-allowed` cursor when disabled.

[Composer markup](../../../../web/typescript/features/comment/CommentInput.tsx) · [Composer styles](../../../../web/typescript/features/comment/comment-input.css) · [Avatar styles](../../../../web/typescript/features/comment/comment-avatar.css) · [Admin login](../../../../web/templates/web/pages/login.html)
