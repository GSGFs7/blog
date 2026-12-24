# Comment composer

The comment composer follows the article's reading typography and surface while keeping identity and actions in a compact toolbar.

## Editor and frame

- Keep the textarea and toolbar inside a rounded `.comment-input__frame` with a subtle `1px` divider between them. Match the article card's translucent gray border. When the textarea has visible focus, highlight the frame with `--color-fg-muted` border and 1px outline around the textarea and toolbar.
- When replying to a comment, render `.comment-input__reply-bar` as an absolutely positioned inset tab that slides up from behind the frame without moving the editor (skip motion for reduced motion preferences) on `--color-surface-subtle`, with rounded top corners and the frame’s top border as its lower edge, showing just `reply <author> (<#floor>)` (truncate long names with an ellipsis) and a ghost cancel button on one line (`×`, also dismissible via `Escape` when the textarea is empty).
- While replying or editing, dock the floating editor near the bottom of the viewport (`1rem` on desktop, `max(0.75rem, env(safe-area-inset-bottom))` on mobile), reserving its original space and masking the bottom gap with `--color-canvas` so underlying comments and the footer do not peek through. Align the selected entry above the reply bar once per selection and allow free scrolling afterward. Return the editor to normal flow on cancel, outside interaction (when not replying), or successful submission.
- Use the reading font for comment text and placeholder copy. The composer uses 16px below `48rem` and 18px at `48rem` and above. The toolbar uses the UI font at 14px.
- Disable the textarea and show `评论前请先登录` in the placeholder when the visitor is signed out (keeping the reply bar visible if a floor number was clicked). Keep the textarea's accessible name independent of its placeholder.

## Toolbar

- Put the avatar and name on the left. While session state is loading, render a non-interactive container with `role="status"` and a reduced-motion-aware avatar pulse. For a signed-out visitor, pair the site's default avatar image with `未登录` and make the group the login link. Dim the link text on hover with `--color-fg-muted`. Truncate long names so the primary action stays visible.
- Place the PoW verification control immediately before `Submit`, separated by a subtle vertical rule, with inline verifying spinner, checked state, and error alert text inside the control.
- Match the login page's admin action with a blue-500 fill, white text, and a blue-400 hover fill when enabled. The comment button has an 84px minimum width, a 36px minimum height, and an 8px radius. Use reduced opacity and the `not-allowed` cursor when disabled.

[Composer markup](../../../../web/typescript/features/comment/composer/CommentInput.tsx) · [Composer styles](../../../../web/typescript/features/comment/composer/comment-input.css) · [Avatar styles](../../../../web/typescript/features/comment/comment-avatar.css) · [Admin login](../../../../web/templates/web/pages/login.html)
