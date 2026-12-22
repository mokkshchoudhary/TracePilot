export function csrfHeader(cookie: string | undefined): Record<string, string> {
  const token = cookie
    ?.split(";")
    .map((part) => part.trim())
    .find((part) => part.startsWith("tp_csrf="))
    ?.slice(8);
  return token ? { "X-CSRF-Token": decodeURIComponent(token) } : {};
}
