export function getCsrfToken(doc: Document = document): string | null {
  const cookie = doc.cookie.split("; ").find((row) => row.startsWith("csrftoken="));
  if (!cookie) {
    return null;
  }

  const value = cookie.slice("csrftoken=".length);
  return value ? decodeURIComponent(value) : null;
}
