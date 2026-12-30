"""Compare text sent to FlatBuffers clients with the Rust SDK."""

import os
from pathlib import Path
from struct import pack
import subprocess
from tempfile import TemporaryDirectory
import unittest

from freenet import ContractKey, bincode, wire
from freenet.errors import ContractError, WsApiError, decode_error
from tests.test_errors import FRAMES
from tests.test_rust_compat import CRATE


RUST = """
use std::io::{self, Read, Write};
use freenet_stdlib::client_api::{
    ClientError, ContractError, ErrorKind, HostResponse, WsApiError,
};
use freenet_stdlib::prelude::{ContractCode, ContractKey, Parameters};

fn send(data: Vec<u8>) {
    io::stdout().write_all(&(data.len() as u32).to_le_bytes()).unwrap();
    io::stdout().write_all(&data).unwrap();
}

fn main() {
    let mut buffer = Vec::new();
    io::stdin().read_to_end(&mut buffer).unwrap();
    let mut input = buffer.as_slice();
    while !input.is_empty() {
        let size = u32::from_le_bytes(input[..4].try_into().unwrap());
        let end = 4 + size as usize;
        let result: Result<HostResponse, ClientError> =
            bincode::deserialize(&input[4..end]).unwrap();
        send(result.unwrap_err().into_fbs_bytes().unwrap());
        input = &input[end..];
    }
    let code = ContractCode::from(vec![1]);
    let params = Parameters::from(vec![]);
    let key = ContractKey::from_params_and_code(params, &code);
    for err in [ContractError::invalid_put(key),
                ContractError::invalid_update(key),
                ContractError::update_exec_error(key, "bad")] {
        let kind = ErrorKind::RequestError(err.into());
        send(ClientError::from(kind).into_fbs_bytes().unwrap());
    }
    send(WsApiError::UnsupportedContractVersion.into_fbs_bytes());
    send(WsApiError::UnpackingContractContainerError(
        io::Error::other("hidden").into()).into_fbs_bytes());
    send(WsApiError::deserialization("bad".to_string()).into_fbs_bytes());
}
"""


def errors():
    for frame in FRAMES.values():
        yield decode_error(frame)
    key = ContractKey.from_code(b"\1")
    yield ContractError.invalid_put(key)
    yield ContractError.invalid_update(key)
    yield ContractError.update_exec_error(key, "bad")
    yield WsApiError("UnsupportedContractVersion")
    yield WsApiError("UnpackingContractContainerError", "hidden")
    yield WsApiError.deserialization("bad")


def message(frame):
    try:
        wire.decode(frame)
    except wire.NodeError as exc:
        return str(exc)
    raise AssertionError("Expected an error reply")


class ReplyTests(unittest.TestCase):
    def test_private(self):
        for value in errors():
            frame = value.to_flatbuffers()
            self.assertEqual(message(frame), str(value))
            for private in (b"sensitive", b"cause", b"hidden", b"bad"):
                self.assertNotIn(private, frame)

    def test_constructors(self):
        key = ContractKey.from_code(b"abc", b"p")
        for value in (ContractError.invalid_put(key),
                      ContractError.invalid_update(key),
                      ContractError.update_exec_error(key, 123)):
            self.assertEqual(value.key, key.instance)
            self.assertEqual(value.code_hash, key.code_hash)
            self.assertNotIn(key.address, str(value))
            self.assertIn(key.address, message(value.to_flatbuffers(
                include_details=True)))

    @unittest.skipUnless(os.getenv("FREENET_TEST_RUST"), "needs Rust")
    def test_rust(self):
        frames = (bincode.encode_error(decode_error(raw))
                  for raw in FRAMES.values())
        data = b"".join(pack("<I", len(f)) + f for f in frames)
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "Cargo.toml").write_text(
                CRATE.replace("sdk-compat", "sdk-error-replies"))
            (root / "src").mkdir()
            (root / "src/main.rs").write_text(RUST)
            out = subprocess.check_output(
                ["cargo", "run", "--quiet"], cwd=root, input=data)
        for value in errors():
            size = int.from_bytes(out[:4], "little")
            rust, out = out[4:4 + size], out[4 + size:]
            encoded = value.to_flatbuffers(include_details=True)
            self.assertEqual(message(encoded), message(rust))
        self.assertEqual(out, b"")
