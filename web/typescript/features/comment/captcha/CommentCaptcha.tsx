import { Show } from "@solidjs/web";

import "./comment-captcha.css";

export type VerificationState = "idle" | "verifying" | "verified" | "error";

export function CommentCaptcha(
  props: Readonly<{
    checkboxRef?: (input: HTMLInputElement) => void;
    verifying: boolean;
    verified: boolean;
    disabled: boolean;
    error: string;
    onToggle: (input: HTMLInputElement) => void;
  }>,
) {
  const state = (): VerificationState => {
    if (props.verifying) return "verifying";
    if (props.error) return "error";
    if (props.verified) return "verified";
    return "idle";
  };

  return (
    <div class="comment-input__captcha">
      <label
        class="comment-input__verification"
        data-state={state()}
        title={state() === "idle" && !props.disabled ? "Click to verify" : undefined}
      >
        <span class="comment-input__mark">
          <input
            ref={(element) => props.checkboxRef?.(element)}
            type="checkbox"
            required
            class="comment-input__checkbox"
            aria-label="I'm not a bot"
            aria-busy={props.verifying ? "true" : undefined}
            checked={props.verifying || props.verified}
            prop:indeterminate={props.verifying}
            disabled={props.disabled}
            onChange={(event) => props.onToggle(event.currentTarget)}
          />
          <span class="comment-input__indicator" aria-hidden="true" />
        </span>
        <Show
          when={props.error}
          fallback={
            <span class="comment-input__label">
              {props.verifying ? "Verifying…" : props.verified ? "U'r a human" : "I'm not a bot"}
            </span>
          }
        >
          <span class="comment-input__error" role="alert" title={props.error}>
            {props.error}
          </span>
        </Show>
      </label>
      <span class="sr-only" aria-live="polite">
        {props.verifying ? "Verifying. Activate to cancel." : props.verified ? "Check passed." : ""}
      </span>
    </div>
  );
}
