export function fileURLToPath(value) {
  const url = value instanceof URL ? value : new URL(value);
  if (url.protocol !== 'file:' || url.host) throw new Error('Only fixed local virtual file URLs are supported');
  return decodeURIComponent(url.pathname);
}
export function pathToFileURL(value) {
  if (!String(value).startsWith('/')) throw new Error('A fixed absolute virtual path is required');
  return new URL('file://' + value);
}
