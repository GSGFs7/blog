import type { Behavior } from "@/core/behaviors";

function focusToken(this: HTMLSelectElement) {
  this.form?.querySelector<HTMLInputElement>('input[name="token"]')?.focus();
}

export default function createOtpVerificationBehavior(): Behavior {
  return {
    mount(root, { signal }) {
      const device = root.querySelector<HTMLSelectElement>('select[name="device"]');
      device?.addEventListener("change", focusToken, { signal });
    },
  };
}
