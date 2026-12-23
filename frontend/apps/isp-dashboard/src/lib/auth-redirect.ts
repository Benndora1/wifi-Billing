/**
 * Sanitize a `?next=` redirect target to a safe, relative dashboard path.
 * Rejects protocol-relative URLs, external origins, backslashes, ASCII control chars,
 * and redirect loops back to `/login`.
 */
export function sanitizeNextPath(raw: string | null): string {
  if (!raw) return "/dashboard";
  const trimmed = raw.trim();
  if (
    !trimmed.startsWith("/") ||
    trimmed.startsWith("//") ||
    trimmed.startsWith("/\\") ||
    trimmed.includes("://") ||
    /[\u0000-\u001f\u007f]/.test(trimmed)
  ) {
    return "/dashboard";
  }
  if (/^\/login(?:[/?#]|$)/.test(trimmed)) {
    return "/dashboard";
  }
  return trimmed;
}
