import { Show } from "@solidjs/web";
import { createMemo, createSignal } from "solid-js";

function avatarInitial(name: string): string {
  const first = Array.from(name.trim())[0];
  return first ? first.toUpperCase() : "?";
}

export function CommentAvatar(props: { avatar: string; guestName: string }) {
  const [failedSrc, setFailedSrc] = createSignal<string | null>(null);
  const src = createMemo(() => props.avatar.trim());

  return (
    <Show
      when={src() !== "" && failedSrc() !== src()}
      fallback={
        <div
          aria-hidden="true"
          class="flex size-10 items-center justify-center rounded-full bg-gray-700 text-sm font-medium text-gray-200 select-none"
        >
          {avatarInitial(props.guestName)}
        </div>
      }
    >
      <img
        alt={`${props.guestName}'s avatar`}
        class="size-10 rounded-full object-cover"
        width={40}
        height={40}
        src={src()}
        onError={() => setFailedSrc(src())}
      />
    </Show>
  );
}
