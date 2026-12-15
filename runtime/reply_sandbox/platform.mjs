// Trusted worker scheduler; the QuickJS realm only sees the guest's own timers.
const epoch = Date.now();
let stamp = 0;
let callback;
let serial = 0;

function now() {
  stamp = Math.max(stamp, Date.now() - epoch);
  return stamp;
}

export function pump() {
  if (!callback || callback.at > now()) return;
  const run = callback.run;
  callback = undefined;
  run();
}

globalThis.performance ??= { now };
globalThis.setTimeout = (run, delay) => {
  if (callback || typeof run !== "function" || delay < 0 || delay > 1000)
    throw new Error("Invalid worker timer");
  callback = { id: ++serial, at: now() + delay, run };
  return serial;
};
globalThis.clearTimeout = (id) => {
  if (callback?.id === id) callback = undefined;
};

globalThis.TextEncoder ??= class TextEncoder {
  encode(text) {
    const bytes = new Uint8Array(text.length * 3);
    let i = 0;
    for (const char of text) {
      let cp = char.codePointAt(0);
      if (cp >= 0xD800 && cp <= 0xDFFF) cp = 0xFFFD;
      if (cp <= 0x7F) bytes[i++] = cp;
      else if (cp <= 0x7FF) {
        bytes[i++] = 0xC0 | (cp >> 6);
        bytes[i++] = 0x80 | (cp & 63);
      } else if (cp <= 0xFFFF) {
        bytes[i++] = 0xE0 | (cp >> 12);
        bytes[i++] = 0x80 | ((cp >> 6) & 63);
        bytes[i++] = 0x80 | (cp & 63);
      } else {
        bytes[i++] = 0xF0 | (cp >> 18);
        bytes[i++] = 0x80 | ((cp >> 12) & 63);
        bytes[i++] = 0x80 | ((cp >> 6) & 63);
        bytes[i++] = 0x80 | (cp & 63);
      }
    }
    return bytes.subarray(0, i);
  }
};

// The Android JavaScript isolate is not a browser and may lack UTF-8 Web APIs.
globalThis.TextDecoder ??= class TextDecoder {
  constructor(_encoding, options) {
    this.ignoreBOM = options?.ignoreBOM === true;
  }
  decode(input) {
    const bytes = input instanceof Uint8Array ? input
      : ArrayBuffer.isView(input) ? new Uint8Array(input.buffer, input.byteOffset, input.byteLength)
      : new Uint8Array(input);
    let result = "";
    let cursor = !this.ignoreBOM && bytes[0] === 0xEF && bytes[1] === 0xBB && bytes[2] === 0xBF ? 3 : 0;
    while (cursor < bytes.length) {
      const first = bytes[cursor++];
      if (first <= 0x7F) { result += String.fromCharCode(first); continue; }
      const count = first >= 0xC2 && first <= 0xDF ? 1
        : first >= 0xE0 && first <= 0xEF ? 2 : first >= 0xF0 && first <= 0xF4 ? 3 : 0;
      let code = first & (0x7F >> (count + 1));
      let read = 0;
      for (; read < count && cursor < bytes.length; read++) {
        const byte = bytes[cursor];
        if (byte < 0x80 || byte > 0xBF ||
            (read === 0 && ((first === 0xE0 && byte < 0xA0) || (first === 0xED && byte > 0x9F) ||
                            (first === 0xF0 && byte < 0x90) || (first === 0xF4 && byte > 0x8F)))) break;
        code = (code << 6) | (byte & 63);
        cursor++;
      }
      result += count && read === count ? String.fromCodePoint(code) : "\uFFFD";
    }
    return result;
  }
};

const alphabet = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";
globalThis.atob ??= (input) => {
  const bytes = new Uint8Array(Math.floor(input.length * 6 / 8));
  let bits = 0;
  let buffer = 0;
  let i = 0;
  for (const char of input) {
    if (char === "=") break;
    const code = alphabet.indexOf(char);
    if (code < 0) throw new TypeError("Invalid base64");
    buffer = (buffer << 6) | code;
    bits += 6;
    if (bits >= 8) bytes[i++] = (buffer >> (bits -= 8)) & 255;
  }
  let result = "";
  for (let at = 0; at < i; at += 4096)
    result += String.fromCharCode(...bytes.subarray(at, Math.min(i, at + 4096)));
  return result;
};
