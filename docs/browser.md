# Use the SDK in a browser

Use Pyodide with a JavaScript bundler. Install the npm packages
`pyodide` and `@noble/hashes`. Serve the Pyodide runtime files from
your app. Serve the SDK wheel from the same origin. Set `wheelUrl` to
the absolute URL of the wheel. The browser needs access to the pure
Python wheels for base58 and flatbuffers.

```js
import { loadPyodide } from "pyodide";
import { blake3 } from "@noble/hashes/blake3.js";

const py = await loadPyodide();
py.registerJsModule("freenet_hash", { blake3 });
await py.loadPackage("micropip");
py.globals.set("wheel_url", wheelUrl);
py.globals.set("endpoint", nodeUrl);
py.globals.set("key", contractKey);
await py.runPythonAsync(`
import micropip
await micropip.install(wheel_url)
from freenet import Client
async with Client(endpoint) as client:
    state = await client[key].read()
`);
```

Use a WebSocket URL that the node permits for your app origin. Use
`wss://` on a secure page. The browser sets the Origin header. It
cannot set a custom Authorization header. An explicit `token=` raises
ValueError. If the node supplies an app session URL, keep it private.
Do not put a bearer token in the URL.

Client, Node and NativeSession select the browser socket on Emscripten.
Use one reader per socket. The adapter closes an overloaded connection
when the unread data exceeds max_size or the queue exceeds 1024 frames.
The browser can allocate a frame before the adapter checks its size.

The browser needs the JavaScript hash function to calculate contract
and delegate IDs. The desktop client still uses the blake3 Python
package. Use the desktop build tools to compile contracts.
