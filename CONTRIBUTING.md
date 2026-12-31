# Contribute to the Freenet Python SDK

For a protocol change, identify the Rust type and the SDK version.
For a guest change, name the backend and the hook. Include a small input,
the expected bytes or state, and the result before the change.

## Test your change

Use Python 3.10 or later. Keep the environment outside the checkout.

```sh
python3 -m venv ../freenet-sdk-env
. ../freenet-sdk-env/bin/activate
python -m pip install '.[dev]'
flake8
python -m unittest discover
```

Use the default Flake8 settings. Use ASD-STE100 Simplified Technical
English in comments and guides. Keep protocol names and error text exact.

For a bug fix, add a test that fails on the previous code. For a wire
change, compare with the pinned Rust or JavaScript implementation.
Include both the request and response when the order matters. For a
stream fix, test cancellation and the next reply on the same connection.

## Submit a pull request

Describe the change and list the tests you ran. Identify skipped tests
that affect your change. Use small commits with one purpose each.

Include one AI disclosure line in the pull request description.
Use `AI assistance: none` if you used no AI tools. Otherwise name the
tool and describe its work. For example, use
`AI assistance: Codex drafted the loopback test. I checked the frames.`
Review every change before you submit it. You are responsible for the
code, tests and rights to the material. Keep your own Git identity.
You do not need to repeat the disclosure on each commit or comment.

## Additional checks

Basic CI checks the disclosure, Python code, tests and release archives.
A maintainer must review the exact commit before starting the
**Extended SDK checks** workflow from main. Run it for changes to
protocol fixtures, codecs, guest compilation or WASM interfaces.
Enter the full commit ID. A new commit needs a new review.

To run the Rust comparison locally, install Cargo and run
`FREENET_TEST_RUST=1 python -m unittest tests.test_rust_compat`.
For JavaScript fixture commands, see `.github/workflows/extended.yml`.
Keep live network tests separate. Use disposable nodes and synthetic data.
