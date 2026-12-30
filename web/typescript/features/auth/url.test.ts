import { expect, test } from "vitest";

import { buildLoginUrl } from "./url";

test("buildLoginUrl encodes return_to and excludes auth routes", () => {
  expect(buildLoginUrl({ pathname: "/", search: "" })).toBe("/login");
  expect(buildLoginUrl({ pathname: "/", search: "" }, { hash: "comments" })).toBe(
    "/login?return_to=%2F%23comments",
  );
  expect(buildLoginUrl({ pathname: "/login", search: "?next=/blog" })).toBe("/login");
  expect(buildLoginUrl({ pathname: "/login", search: "" }, { hash: "#comments" })).toBe("/login");
  expect(buildLoginUrl({ pathname: "/account/two_factor/verify", search: "" })).toBe("/login");
  expect(buildLoginUrl({ pathname: "/not-admin/posts", search: "" })).toBe("/login");
  expect(buildLoginUrl({ pathname: "/blog/post-1", search: "?tab=1" })).toBe(
    "/login?return_to=%2Fblog%2Fpost-1%3Ftab%3D1",
  );
  expect(buildLoginUrl({ pathname: "/blog/post-1", search: "?tab=1" }, { hash: "comments" })).toBe(
    "/login?return_to=%2Fblog%2Fpost-1%3Ftab%3D1%23comments",
  );
  expect(buildLoginUrl({ pathname: "/blog/post-1", search: "" }, { hash: "#comments" })).toBe(
    "/login?return_to=%2Fblog%2Fpost-1%23comments",
  );
});
