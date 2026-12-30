# Check a release

Use a clean checkout and Python 3.10 or later. Run these commands in the
project root. Keep the environment outside the checkout so that Flake8
checks only the project. Choose a new output directory for each build.

```sh
env_dir=$(mktemp -d)
python3 -m venv "$env_dir"
source "$env_dir/bin/activate"
python -m pip install --upgrade pip
python -m pip install --only-binary=:all: '.[dev]'
flake8
python -m unittest discover
out=$(mktemp -d)
python -m build --outdir "$out"
python tools/check_dist.py "$out"
echo "$out"
```

The build produces a source archive and builds the wheel from that archive.
To build offline after setup, add `--no-isolation` to the build command.

The check uses Twine in strict mode. It renders the package description.
It compares both archives with the checkout and verifies the command
entry point. It installs the wheel in a temporary directory without access
to an index. It runs the CLI and the test suite there with dependencies
from the active environment. Tests use local sockets. These commands do
not publish files.

Before publication, confirm the version, project ownership, distribution
rights and license. Inspect the package description and both archives.

To test guest memory, install Wasmtime for Python in the test
environment. The tests also need the PocketPy build tools.
Run the following command after you set up the compiler.

```sh
FREENET_TEST_WASMTIME=1 python -m unittest tests.test_memory
```
