const LOGIN_EXCLUDED_PREFIXES = ["/login", "/logout", "/account", "/not-admin"];

export function buildLoginUrl(location: Pick<Location, "pathname" | "search">): string {
  const pathname = location.pathname || "/";
  const isExcluded = LOGIN_EXCLUDED_PREFIXES.some(
    (prefix) => pathname === prefix || pathname.startsWith(`${prefix}/`),
  );
  if (isExcluded || (pathname === "/" && !location.search)) {
    return "/login";
  }

  const returnTo = `${pathname}${location.search}`;
  return `/login?return_to=${encodeURIComponent(returnTo)}`;
}
