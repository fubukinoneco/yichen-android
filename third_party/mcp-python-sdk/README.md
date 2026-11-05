# Official MCP Python SDK

The `1.30.0` directory is the unchanged content of the official
`mcp-1.30.0-py3-none-any.whl`. Its MIT license and distribution metadata remain
inside `mcp-1.30.0.dist-info`.

Source: https://github.com/modelcontextprotocol/python-sdk/tree/v1.30.0

Android packages this SDK as Python source, with the client import dependencies
pinned in `requirements-android.txt`. This avoids resolving the SDK's optional
OAuth/JWT cryptography dependencies for a client which does not use them. No
fake JWT or cryptography modules are installed. Bearer credentials, when a user
explicitly configures them, are service-specific; model-channel credentials are
not reused. Adding OAuth requires a separate dependency and platform review.

The normal client import was verified without JWT/cryptography. The host
Streamable HTTP protocol test does not replace Android device verification.
