"""Write native error frames that a Rust host can send."""

from struct import pack
import unittest

from freenet import SecretsId, bincode
from freenet.errors import (
    ContractError, DelegateError, NativeError, RequestError, decode_error,
)
from tests.test_errors import FRAMES


class NativeErrorTests(unittest.TestCase):
    def test_all_variants(self):
        for name, frame in FRAMES.items():
            with self.subTest(name=name):
                self.assertEqual(bincode.encode_error(decode_error(frame)),
                                 frame)

    def test_host(self):
        for cause in ("", "błąd\x00🔧"):
            data = cause.encode()
            frame = bincode.encode_error(NativeError(9, cause))
            self.assertEqual(frame, pack("<IIQ", 1, 9, len(data)) + data)
            with self.assertRaises(NativeError) as caught:
                bincode.decode(frame)
            self.assertEqual(caught.exception.cause, cause)
        client = NativeError(7, client_id=2**64 - 1)
        self.assertEqual(bincode.encode_error(client),
                         pack("<IIQ", 1, 7, 2**64 - 1))
        secret = SecretsId.from_key(b"private")
        error = DelegateError(8, operation="MissingSecret", key=bytes(32),
                              code_hash=bytes(32), secret_id=secret)
        self.assertNotIn("private", repr(error))
        self.assertNotIn("private", str(vars(error)))
        frame = bincode.encode_error(error)
        self.assertEqual(decode_error(frame).secret_id, secret)

    def test_invalid(self):
        for error in (
            NativeError(7, client_id=-1), NativeError(7, client_id=True),
            NativeError(7, client_id=2**64), NativeError(9),
            NativeError(3, key=b"x", code_hash=bytes(32)),
            NativeError(3, key=bytes(32), code_hash=bytes(33)),
            NativeError(0, cause="extra"), NativeError(0, operation="Put"),
            NativeError(8), RequestError(8, operation="unknown"),
            ContractError(8, operation="MissingContract"),
            DelegateError(8, operation="ForbiddenSecretAccess"),
        ):
            with self.subTest(error=error), self.assertRaises(ValueError):
                bincode.encode_error(error)
        with self.assertRaises(TypeError):
            bincode.encode_error(ValueError("unrelated"))
