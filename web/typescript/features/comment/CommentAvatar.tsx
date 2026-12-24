import { dynamic, Show } from "@solidjs/web";
import { createMemo, createSignal } from "solid-js";

import "./comment-avatar.css";

function avatarInitial(name: string): string {
  const first = Array.from(name.trim())[0];
  return first ? first.toUpperCase() : "?";
}

export function CommentAvatar(props: {
  avatar: string;
  guestName: string;
  variant: "horizontal" | "vertical";
  size?: "md" | "sm";
  href?: string;
  ariaLabel?: string;
  loading?: boolean;
}) {
  const [failedSrc, setFailedSrc] = createSignal<string | null>(null);
  const src = createMemo(() => props.avatar.trim());
  const Identity = dynamic(() => (props.href ? "a" : "div"));

  return (
    <Identity
      class={[
        "comment-avatar",
        `comment-avatar--${props.variant}`,
        { "comment-avatar--sm": props.size === "sm" },
      ]}
      href={props.href}
      hx-boost={props.href ? "false" : undefined}
      aria-label={props.ariaLabel}
      data-loading={props.loading ? "" : undefined}
    >
      <Show
        when={src() !== "" && failedSrc() !== src()}
        fallback={
          <span aria-hidden="true" class="comment-avatar__image comment-avatar__fallback">
            {avatarInitial(props.guestName)}
          </span>
        }
      >
        <img
          alt={props.href || props.loading ? "" : `${props.guestName}'s avatar`}
          class="comment-avatar__image"
          width={props.size === "sm" ? 32 : 40}
          height={props.size === "sm" ? 32 : 40}
          src={src()}
          decoding="async"
          onError={(event) => setFailedSrc(event.currentTarget.getAttribute("src"))}
        />
      </Show>
      <span
        class="comment-avatar__name"
        title={props.variant === "vertical" ? props.guestName : undefined}
        role={props.loading !== undefined ? "status" : undefined}
      >
        {props.guestName}
      </span>
    </Identity>
  );
}
