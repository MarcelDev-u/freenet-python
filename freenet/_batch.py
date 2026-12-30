"""Generate PocketPy glue for contracts that handle whole update batches."""

import ast

from . import _hooks


def enabled(tree: ast.Module) -> bool:
    return any(isinstance(fn, ast.FunctionDef) and fn.name == "update_batch"
               for fn in tree.body)


def signatures(tree: ast.Module, kind: str) -> dict[str, tuple[str, ...]]:
    signatures = _hooks.SIGNATURES[kind]
    if kind != "contract" or not enabled(tree):
        return signatures
    signatures = signatures.copy()
    for name in ("update", "update_related"):
        if any(isinstance(fn, ast.FunctionDef) and fn.name == name
               for fn in tree.body):
            raise ValueError(f"Use update_batch instead of {name}")
        del signatures[name]
    signatures["update_batch"] = ("state", "updates")
    return signatures


SHIM = """
from freenet.guest import _run_batch as _sdk_run_batch

def _sdk_batch(state, raw, *args):
    return _sdk_run_batch(update_batch, state, raw, *args)
"""


UPDATE = """
        let data = bincode::serialize(&updates)
            .map_err(|_| ContractError::InvalidUpdate)?;
        let result = update_batch(&state, &data, params)
            .ok_or(ContractError::InvalidUpdate)?;
        match result.as_slice() {
            [0, next @ ..] if validate(next, params) == Some(true) => {
                Ok(UpdateModification::valid(State::from(next.to_vec())))
            }
            [1, requests @ ..] => {
                let (entries, tail) = requests.as_chunks::<33>();
                if !tail.is_empty() {
                    return Err(ContractError::InvalidUpdate);
                }
                let mut related = Vec::with_capacity(entries.len());
                for entry in entries {
                    let (key, mode) = entry.split_first_chunk::<32>().unwrap();
                    let mode = match mode {
                        [0] => RelatedMode::StateOnce,
                        [1] => RelatedMode::StateThenSubscribe,
                        _ => return Err(ContractError::InvalidUpdate),
                    };
                    related.push(RelatedContract {
                        contract_instance_id: ContractInstanceId::new(*key),
                        mode,
                    });
                }
                UpdateModification::requires(related)
            }
            _ => Err(ContractError::InvalidUpdate),
        }
"""
