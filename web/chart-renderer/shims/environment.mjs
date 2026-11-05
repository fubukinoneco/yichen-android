const denied = () => { throw new Error('Process and filesystem side effects are not available in the fixed browser renderer'); };
export const process = Object.seal({
  argv: Object.freeze(['browser', 'fixed-renderer', 'registration.json', 'native.html']),
  env: Object.freeze({ ARCHIFY_DIAGNOSTIC_FORMAT: 'json' }),
  platform: 'browser', exitCode: 0, cwd: () => '/', exit: denied,
  stdout: Object.freeze({ write: denied }), stderr: Object.freeze({ write: denied }),
});
export const Buffer = Object.freeze({ byteLength: (value) => new TextEncoder().encode(String(value)).byteLength });
