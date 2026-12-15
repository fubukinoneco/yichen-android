// WebView 113 can terminate the AndroidX isolate on background Wasm compilation.
// Compile this packaged module on the isolate thread, never on the Android UI thread.
async function instantiate(input, imports) {
  if (input instanceof WebAssembly.Module) return new WebAssembly.Instance(input, imports);
  const module = new WebAssembly.Module(input);
  return { module, instance: new WebAssembly.Instance(module, imports) };
}

export { instantiate as "WebAssembly.instantiate" };
