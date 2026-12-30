"""Generate the same PUT and GET pairs for both native Rust checks."""

import os
from random import Random

from freenet import requests, wire


def pairs():
    seed = int(os.getenv("FREENET_HOST_SEED", "7685946080881008110"))
    rng = Random(seed)
    for _ in range(256):
        code, params, state = (rng.randbytes(rng.randint(1, limit))
                               for limit in (64, 128, 1024))
        related = {
            rng.randbytes(32): None,
            rng.randbytes(32): b"",
            rng.randbytes(32): state[:30],
        }
        request = requests.Put(code, params, state, related, False, False)
        reply = wire.Response("get", request.key, state, code=code,
                              parameters=params,
                              code_hash=wire.code_hash(code))
        yield request, reply
