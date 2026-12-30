const LOGIN_EXCLUDED_PREFIXES = ["/login", "/logout", "/account", "/not-admin"];

export function buildLoginUrl(
  location: Pick<Location, "pathname" | "search">,
  options?: { hash?: string },
): string {
  const pathname = location.pathname || "/";
  const hash = options?.hash
    ? options.hash.startsWith("#")
      ? options.hash
      : `#${options.hash}`
    : "";
  const isExcluded = LOGIN_EXCLUDED_PREFIXES.some(
    (prefix) => pathname === prefix || pathname.startsWith(`${prefix}/`),
  );
  if (isExcluded || (pathname === "/" && !location.search && !hash)) {
    return "/login";
  }

  const returnTo = `${pathname}${location.search}${hash}`;
  return `/login?return_to=${encodeURIComponent(returnTo)}`;
}
