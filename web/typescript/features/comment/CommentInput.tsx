import { Show } from "@solidjs/web";

import { buildLoginUrl } from "@/features/auth/url";
import { useOAuthSession } from "@/features/auth/use-session";

import { CommentAvatar } from "./CommentAvatar";

import "./comment-input.css";

export function CommentInput(props: Readonly<{ defaultAvatarUrl: string }>) {
  const { session, loading } = useOAuthSession();

  return (
    <form
      class="comment-input my-8"
      onSubmit={(event) => {
        event.preventDefault();

        // TODO
      }}
    >
      <textarea
        required
        disabled={!loading() && !session()}
        aria-label="评论内容"
        placeholder={loading() || session() ? "留个评论？" : "发表评论前请先登录"}
        class="comment-input__editor"
        name="content"
      />

      <div class="comment-input__footer">
        <Show
          when={session()}
          fallback={
            <CommentAvatar
              avatar={props.defaultAvatarUrl}
              guestName={loading() ? "正在确认登录状态…" : "未登录"}
              variant="horizontal"
              href={loading() ? undefined : buildLoginUrl(window.location)}
              ariaLabel={loading() ? undefined : "未登录，前往登录"}
              loading={loading()}
            />
          }
        >
          {(user) => (
            <CommentAvatar
              avatar={user().avatar}
              guestName={user().name || "已登录"}
              variant="horizontal"
            />
          )}
        </Show>

        <div class="comment-input__verification" />

        <button class="comment-input__action" type="submit" disabled>
          Submit
        </button>
      </div>
    </form>
  );
}
