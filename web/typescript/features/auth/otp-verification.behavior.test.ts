import { expect, test } from "vitest";

import createOtpVerificationBehavior from "./otp-verification.behavior";

test("switching verification methods immediately focuses the code field", ({ onTestFinished }) => {
  const form = document.createElement("form");
  form.innerHTML = `
    <select name="device"><option>Authenticator</option><option>Recovery</option></select>
    <input name="token" value="123">
  `;
  document.body.append(form);
  const controller = new AbortController();
  onTestFinished(() => {
    controller.abort();
    form.remove();
  });
  createOtpVerificationBehavior().mount(form, { document, signal: controller.signal });

  const device = form.querySelector("select")!;
  const token = form.querySelector("input")!;
  for (const index of [1, 0]) {
    device.focus();
    device.selectedIndex = index;
    device.dispatchEvent(new Event("change"));
    expect(document.activeElement).toBe(token);
    expect(token.value).toBe("123");
  }
});
