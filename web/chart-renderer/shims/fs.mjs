import resources from 'chart:resources';
import { fileURLToPath } from './url.mjs';

export function readFileSync(value, encoding) {
  const key = value instanceof URL ? fileURLToPath(value) : String(value);
  if (encoding !== 'utf8' || !Object.hasOwn(resources, key)) throw new Error(`Virtual filesystem access denied: ${key}`);
  return resources[key];
}
export default Object.freeze({ readFileSync });
