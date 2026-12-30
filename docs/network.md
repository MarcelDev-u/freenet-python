# Test propagation between local nodes

Run this optional test from the SDK checkout. Use a trusted Freenet
Core executable. The runner starts three processes on IPv4 loopback.
It does not use a running node or connect to the public Freenet network.

Install the SDK and `cryptography` 40 or later in your Python environment.
The runner uses this package to get the public key from the temporary
gateway key pair. Install Cargo and the `wasm32-unknown-unknown` target
if you need to build the SDK flags fixture.

```sh
python -m pip install . 'cryptography>=40'
python -m freenet init flags
python -m freenet build flags -o flags.wasm
python -m tests.live_network flags.wasm --node freenet
```

You can reuse the compiled module. Supply the executable path with
`--node` to test a specific Core build. Each run uses new contract
parameters, separate data directories and ports selected by the OS.

The gateway starts with `--is-gateway`. Both peers use its loopback
address and public key. All three use `--skip-load-from-network` to
disable gateway discovery. The runner disables telemetry and automatic
updates. It checks the peer addresses at startup and stops if it finds
a peer outside the test. The clients bypass proxies for loopback.

1. The publisher deploys the flags contract with flag 7 set.
2. The reader gets the 256-byte state and confirms a subscription.
3. The publisher sets flag 42 with a delta.
4. The reader waits for a notification with flag 42. It unsubscribes,
   then verifies that exactly flags 7 and 42 are set.

The run has a 90-second deadline. A failed check exits with an error.
The runner stops the nodes and removes temporary data on exit. It allows
up to three seconds for each process to stop before it forces a stop.

Core 1.0.1 and 1.0.2 both passed these checks on macOS. This test
covers propagation across two distinct peers. The peers can connect
directly, so it does not prove that the gateway relayed the update.
