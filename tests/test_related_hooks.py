"""Check related contract hooks in both Python backends."""

import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest

from freenet import wasm
from tests.test_static import COUNTER


HOOKS = """
def related_keys(state, params):
    return params

def validate_related(state, key, data, params) -> bool:
    return len(data) <= 1 and data != b"x"

def update_related(state, key, data, delta: bool, params):
    return bytes([key[0]]) if delta else data
"""

RUST = """
#[test]
fn related_validation() {
    use std::collections::HashMap;
    let a = ContractInstanceId::new([1; 32]);
    let b = ContractInstanceId::new([2; 32]);
    let check = |params: Vec<u8>, related: RelatedContracts<'static>| {
        PythonContract::validate_state(
            params.into(), vec![0].into(), related,
        ).unwrap()
    };
    let params = [b.as_bytes(), a.as_bytes(), b.as_bytes()].concat();
    assert_eq!(check(params.clone(), RelatedContracts::new()),
               ValidateResult::RequestRelated(vec![a, b]));
    let supplied = |state: Vec<u8>| RelatedContracts::from(HashMap::from([
        (a, Some(State::from(state))), (b, None),
    ]));
    assert_eq!(check(params.clone(), supplied(vec![])),
               ValidateResult::RequestRelated(vec![b]));
    assert_eq!(check(params, supplied(vec![0, 0])), ValidateResult::Invalid);
    assert_eq!(check(a.as_bytes().to_vec(), supplied(vec![])),
               ValidateResult::Valid);
    assert_eq!(check(vec![0; 31], supplied(vec![])), ValidateResult::Invalid);
}

#[test]
fn related_updates() {
    use UpdateData::*;
    let key = ContractInstanceId::new([7; 32]);
    let apply = |input| PythonContract::update_state(
        key.as_bytes().to_vec().into(), vec![1].into(), vec![input],
    ).map(|result| result.unwrap_valid().into_bytes());
    assert_eq!(apply(RelatedState {
        related_to: key, state: vec![3].into(),
    }).unwrap(), vec![3]);
    assert_eq!(apply(RelatedDelta {
        related_to: key, delta: vec![8].into(),
    }).unwrap(), vec![7]);
    assert_eq!(apply(RelatedStateAndDelta {
        related_to: key, state: vec![4].into(), delta: vec![5].into(),
    }).unwrap(), vec![4]);
    assert!(apply(RelatedState {
        related_to: ContractInstanceId::new([9; 32]), state: vec![1].into(),
    }).is_err());
    assert!(apply(RelatedState {
        related_to: key, state: vec![b'x'].into(),
    }).is_err());
    assert!(apply(RelatedState {
        related_to: key, state: vec![].into(),
    }).is_err());
}
"""


class RelatedTests(unittest.TestCase):
    def test_optional_hooks(self):
        for backend in ("static", "embedded"):
            with self.subTest(backend=backend), TemporaryDirectory() as tmp:
                project = wasm.create(Path(tmp) / "p", backend=backend,
                                      source=COUNTER + HOOKS)
                root = project / "src"
                for name in ("related_keys", "validate_related",
                             "update_related"):
                    self.assertEqual((root / "lib.rs").read_text().count(
                        f"fn {name}("), 1)
                    if backend == "embedded":
                        self.assertTrue((root / f"{name}.bin").read_bytes())

    def test_reject_bad_hooks(self):
        for backend in ("static", "embedded"):
            for extra in (
                "def related_keys(state): return True",
                "def validate_related(s, k, v): return v",
                "def update_related(s, k, v): return s",
                "def update_related(s, k, v, d: bytes): return s",
                HOOKS * 2,
            ):
                with self.subTest(backend=backend, hook=extra[:50]):
                    with TemporaryDirectory() as tmp:
                        with self.assertRaises(ValueError):
                            wasm.create(Path(tmp) / "p", backend=backend,
                                        source=COUNTER + extra)

    @unittest.skipUnless(os.getenv("FREENET_TEST_RUST") == "1",
                         "Set FREENET_TEST_RUST=1 to run Cargo")
    def test_generated_contracts(self):
        for backend in ("static", "embedded"):
            with self.subTest(backend=backend), TemporaryDirectory() as tmp:
                project = wasm.create(Path(tmp) / "p", backend=backend,
                                      source=COUNTER + HOOKS)
                self.assertTrue(wasm.build(project))
                with (project / "src/lib.rs").open("a") as source:
                    source.write(RUST)
                subprocess.run(["cargo", "test", "--lib", "--locked"],
                               cwd=project, check=True)
