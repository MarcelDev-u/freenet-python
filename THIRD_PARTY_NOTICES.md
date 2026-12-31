# Third-party notices

The MIT license in LICENSE covers the SDK. It does not replace the
licenses of dependencies or of code that you add to a guest.

## SDK archives

The wheel contains Python modules and type information. The source
archive also contains tests, fixtures and guides. The SDK declares
its Python dependencies in pyproject.toml. The archives do not include
the installed packages, the Zig compiler or the Rust standard library.

## Generated WASM

The build uses [freenet-stdlib 0.12.4](https://crates.io/crates/freenet-stdlib/0.12.4)
under [LGPL-3.0-only](https://www.gnu.org/licenses/lgpl-3.0.html).
Cargo retrieves the crate separately. Before you distribute a linked
module, check the license terms for notices, source code and relinking.
Keep the build files, dependency versions and any changes to the library.

The PocketPy backend downloads [PocketPy 2.2.1](https://github.com/pocketpy/pocketpy/tree/v2.2.1).
The SDK includes the following notice in the generated Rust source.
Keep the notice with copies of the runtime.

MIT License

Copyright (c) 2026 blueloveTH

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
