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
ValueError. A Core-hosted app runs in a frame. Use a URL such as
`ws://127.0.0.1:7509/v1/contract/command` on a local HTTP node. The
protocol and host must match the node. Core supplies a WebSocket bridge
that identifies the app. Do not copy the session token or put a bearer
token in the URL.

Client, Node and NativeSession select the browser socket on Emscripten.
Use one reader per socket. The adapter closes an overloaded connection
when the unread data exceeds max_size or the queue exceeds 1024 frames.
The browser can allocate a frame before the adapter checks its size.

The browser needs the JavaScript hash function to calculate contract
and delegate IDs. The desktop client still uses the blake3 Python
package. Use the desktop build tools to compile contracts.

## Test a wheel in Firefox

Run this optional test from the SDK checkout. Use Firefox, a local
Freenet Core executable, npm, Cargo and the Rust target
`wasm32-unknown-unknown`. Use a Python environment with the SDK
dependencies and the `build` package. Use new directories for the assets
and wheel. The commands below use a POSIX shell.

```sh
python -m pip install . build
python -m build --wheel --outdir browser-wheel
mkdir browser-assets
npm install --prefix browser-assets --ignore-scripts pyodide@314.0.8 @noble/hashes@2.5.1
python -m pip download --only-binary=:all: --no-deps -d browser-assets base58 flatbuffers
python -m tests.live_browser --assets browser-assets --wheel browser-wheel/*.whl
```

Supply `--node PATH` and `--firefox PATH` if the executables are outside
the search path. The runner also checks the standard macOS Firefox app.
Use the listed npm versions because the runner packages specific files.
The build tools can download dependencies during setup. The test app
loads its runtime and wheels from the disposable node.

The runner starts Core in local mode on IPv4 loopback. It creates a new
Firefox profile and opens a web app through Core's normal shell. The app
contains the selected SDK wheel and its two pure Python dependencies.
Pyodide extracts the wheel files directly. The test does not use a
package index in the browser.

The delegate permits only the app's contract ID. A native client must
receive a denial. The app must receive its own ID and a message that the
delegate stored in its context. The app also checks the installed wheel
version, a BLAKE3 result, a FlatBuffers write and a native bincode read.
The desktop client verifies the result through a separate status contract.
Success prints `b'passed'`. A failed stage or a 60-second browser timeout
stops the test. The runner removes the temporary profile and node data
on exit.
