function normalize(value) {
  const result = [];
  for (const segment of String(value).replaceAll('\\', '/').split('/')) {
    if (!segment || segment === '.') continue;
    if (segment === '..') result.pop(); else result.push(segment);
  }
  return '/' + result.join('/');
}
export function resolve(...values) {
  let result = '/';
  for (const value of values) {
    if (value === undefined) continue;
    result = String(value).startsWith('/') ? String(value) : result + '/' + value;
  }
  return normalize(result);
}
export const join = (...values) => normalize(values.join('/'));
export const dirname = (value) => normalize(String(value).slice(0, String(value).lastIndexOf('/')));
export const basename = (value) => String(value).split('/').at(-1);
export const isAbsolute = (value) => String(value).startsWith('/');
export const sep = '/';
export default { resolve, join, dirname, basename, isAbsolute, sep };
