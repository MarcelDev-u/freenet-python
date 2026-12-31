# Report a security issue

For the current beta, report failures that expose a token or delegate
secret, bypass a guest restriction, or corrupt state across clients.

Use **Security > Report a vulnerability** on GitHub if available.
If the button is absent, open an issue titled **Private contact request**
and ask the maintainer for a private channel. Omit all technical details
from that issue.

In the private report, give the SDK version, Python version, node version
and affected backend. Include the smallest local example, the expected
result and the actual result. For a frame error, include the frame order
and lengths. Replace tokens, keys and private payloads with test values.
Do not attach a real delegate secret store.

Use a local node or a loopback server. Do not send test frames to
public peers. For ordinary compatibility bugs, use the public issue
tracker with a synthetic fixture.
