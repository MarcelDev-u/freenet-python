"""Supply all related states to a PocketPy validation hook."""

import ast


def enabled(tree: ast.Module) -> bool:
    return any(isinstance(fn, ast.FunctionDef) and fn.name == "validate"
               and len(fn.args.posonlyargs + fn.args.args) == 3
               for fn in tree.body)


SHIM = """
from freenet.guest import _run_validation as _sdk_run_validation

def _sdk_validate(state, raw, params):
    return _sdk_run_validation(validate, state, raw, params)
"""

BODY = """
        // A HashMap can present the same inputs in a different order.
        let sorted: std::collections::BTreeMap<_, _> =
            related.states().map(|(key, data)| (**key, data)).collect();
        let data = bincode::serialize(&sorted)
            .map_err(|_| ContractError::InvalidState)?;
        let result = check_state(&state, params, &data);
        Ok(result.unwrap_or(ValidateResult::Invalid))
"""

HELPERS = """
fn check_state(state: &[u8], params: &[u8], data: &[u8])
    -> Option<ValidateResult> {
    let result = validate_inputs(state, data, params)?;
    match result.as_slice() {
        [0] => Some(ValidateResult::Valid),
        [2, ids @ ..] if !ids.is_empty() => {
            let (keys, tail) = ids.as_chunks::<32>();
            if !tail.is_empty() { return None; }
            let ids = keys.iter().copied().map(ContractInstanceId::new);
            Some(ValidateResult::RequestRelated(ids.collect()))
        }
        _ => Some(ValidateResult::Invalid),
    }
}

// Only validate_state gets the related map. Core resolves requests there.
fn validate(state: &[u8], params: &[u8]) -> Option<bool> {
    let result = check_state(state, params, &[0; 8])?;
    Some(!matches!(result, ValidateResult::Invalid))
}
"""
