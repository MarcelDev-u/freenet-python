"""Rust entry points for the Python authoring backends."""

import ast
from collections.abc import Container

from . import _validation


def rust_stub(fn: ast.FunctionDef) -> bool:
    """A single ellipsis selects a Rust implementation for this hook."""
    stmt = fn.body[0]
    return (len(fn.body) == 1 and isinstance(stmt, ast.Expr)
            and isinstance(stmt.value, ast.Constant)
            and stmt.value.value is Ellipsis)


def rust_hook(name: str) -> str:
    """Keep the caller's Rust code outside the generated library."""
    entry = "process_message" if name == "process" else name
    return (f'#[path = "{name}.rs"] mod native_{name};\n'
            f'use native_{name}::{name} as {entry};\n')


REQUIRED: dict[str, tuple[str, ...]] = {
    "validate": ("state",),
    "update": ("state", "data", "delta"),
    "summarize": ("state",),
    "get_delta": ("state", "summary"),
}
RELATED: dict[str, tuple[str, ...]] = {
    "related_keys": ("state",),
    "validate_related": ("state", "key", "data"),
    "update_related": ("state", "key", "data", "delta"),
}
SIGNATURES: dict[str, dict[str, tuple[str, ...]]] = {
    "contract": {**REQUIRED, **RELATED},
    "delegate": {"process": ("message",)},
}
PREDICATES = {"validate", "validate_related"}


def take_marker(tree: ast.Module, kind: str) -> bool:
    """Consume only a direct import and decorator on the update hook."""
    name = "update_validates"
    imported = False
    for node in tree.body.copy():
        if (isinstance(node, ast.ImportFrom) and not node.level
                and node.module == "freenet.guest"):
            for item in node.names.copy():
                if item.name == name:
                    if item.asname:
                        raise ValueError("Import update_validates directly")
                    imported = True
                    node.names.remove(item)
            if not node.names:
                tree.body.remove(node)
    if not imported:
        return False

    hooks = [fn for fn in tree.body if isinstance(fn, ast.FunctionDef)]
    marked = False
    for fn in hooks:
        if not any(isinstance(dec, ast.Name) and dec.id == name
                   for dec in fn.decorator_list):
            continue
        if (kind != "contract" or len(fn.decorator_list) != 1
                or fn.name not in {"update", "update_batch"}):
            raise ValueError("Use @update_validates on update or "
                             "update_batch only")
        fn.decorator_list.clear()
        marked = True
    related = {"related_keys", "validate_related"}
    if marked and (_validation.enabled(tree)
                   or any(fn.name in related for fn in hooks)):
        raise ValueError("update_validates requires local validation "
                         "without related contracts")
    return marked


def contract(hooks: Container[str], *, update: str = "",
             validation: str = "", marker: bool = False) -> str:
    """Supply defaults only for the hooks the author omitted."""
    wrapper = CONTRACT
    if not validation:
        wrapper += _DEPENDENCIES
    wrapper += "" if update else _APPLY
    wrapper += "#[contract(update_validates)]" if marker else "#[contract]"
    wrapper += _VALIDATE
    wrapper += (validation or _VALIDATE_BODY) + _UPDATE_START
    wrapper += (update or _UPDATE) + _SUMMARY
    if validation and update:
        return wrapper
    if "related_keys" not in hooks:
        wrapper += """
fn related_keys(_: &[u8], _: &[u8]) -> Option<Vec<u8>> {
    Some(Vec::new())
}
"""
    if "validate_related" not in hooks:
        wrapper += """
fn validate_related(
    _: &[u8], _: &[u8], _: &[u8], _: &[u8]
) -> Option<bool> { Some(true) }
"""
    if not update and "update_related" not in hooks:
        wrapper += """
fn update_related(
    _: &[u8], _: &[u8], _: &[u8], _: bool, _: &[u8]
) -> Option<Vec<u8>> { None }
"""
    for name in ("related_keys", "validate_related"):
        if validation and name == "validate_related":
            continue
        flag = "true" if name in hooks else "false"
        wrapper += f"const HAS_{name.upper()}: bool = {flag};\n"
    return wrapper


CONTRACT = """use freenet_stdlib::prelude::*;

struct PythonContract;

// Hook signatures also serve native extensions. Keep their Option ABI.
// Consume any explicit rejection before returning from each entry point.
thread_local! {
    static REJECTION: std::cell::Cell<Option<ContractError>> =
        const { std::cell::Cell::new(None) };
}

#[allow(dead_code)]
fn reject<T>(error: ContractError) -> Option<T> {
    REJECTION.set(Some(error));
    None
}

fn checked<T>(run: impl FnOnce() -> Result<T, ContractError>)
    -> Result<T, ContractError> {
    REJECTION.set(None);
    let result = run();
    match REJECTION.take() {
        Some(error) => Err(error),
        None => result,
    }
}

"""

_DEPENDENCIES = """fn dependencies(
    state: &[u8], params: &[u8],
) -> Option<std::collections::BTreeSet<[u8; 32]>> {
    let ids = related_keys(state, params)?;
    let (keys, tail) = ids.as_chunks::<32>();
    if !tail.is_empty() { return None; }
    Some(keys.iter().copied().collect())
}

"""


_APPLY = """fn apply_related(
    current: &[u8], key: ContractInstanceId, data: &[u8],
    delta: bool, params: &[u8],
) -> Option<Vec<u8>> {
    if HAS_RELATED_KEYS {
        let ids = related_keys(current, params)?;
        let (keys, tail) = ids.as_chunks::<32>();
        if !tail.is_empty() || !keys.contains(&*key) { return None; }
    }
    if !delta && !validate_related(current, key.as_bytes(), data, params)? {
        return None;
    }
    update_related(current, key.as_bytes(), data, delta, params)
}

"""


_VALIDATE = """
impl ContractInterface for PythonContract {
    fn validate_state(
        parameters: Parameters<'static>, state: State<'static>,
        related: RelatedContracts<'static>,
    ) -> Result<ValidateResult, ContractError> {
        checked(|| {
        let params = parameters.as_ref();
"""

_VALIDATE_BODY = """        if validate(&state, params) != Some(true) {
            return Ok(ValidateResult::Invalid);
        }
        if !HAS_RELATED_KEYS && !HAS_VALIDATE_RELATED {
            return Ok(ValidateResult::Valid);
        }
        let Some(mut missing) = dependencies(&state, params) else {
            return Ok(ValidateResult::Invalid);
        };
        for (key, value) in related.states() {
            if HAS_RELATED_KEYS && !missing.contains(&**key) {
                continue;
            }
            if let Some(data) = value {
                if validate_related(&state, key.as_bytes(), data, params)
                    != Some(true)
                {
                    return Ok(ValidateResult::Invalid);
                }
                missing.remove(&**key);
            } else {
                missing.insert(**key);
            }
        }
        if missing.is_empty() {
            Ok(ValidateResult::Valid)
        } else {
            let ids = missing.into_iter().map(ContractInstanceId::new);
            Ok(ValidateResult::RequestRelated(ids.collect()))
        }
"""

_UPDATE_START = """        })
    }

    fn update_state(
        parameters: Parameters<'static>, state: State<'static>,
        updates: Vec<UpdateData<'static>>,
    ) -> Result<UpdateModification<'static>, ContractError> {
        checked(|| {
        let params = parameters.as_ref();
        if validate(&state, params) != Some(true) {
            return Err(ContractError::InvalidState);
        }
"""


_UPDATE = """        let mut current = state.into_bytes();
        for change in updates {
            let next = match change {
                UpdateData::Delta(data) if data.is_empty() => continue,
                UpdateData::Delta(data) => {
                    update(&current, &data, true, params)
                }
                UpdateData::State(data)
                | UpdateData::StateAndDelta { state: data, .. }
                    if validate(&data, params) == Some(true) => {
                    update(&current, &data, false, params)
                }
                UpdateData::RelatedState { related_to, state }
                | UpdateData::RelatedStateAndDelta {
                    related_to, state, ..
                } => {
                    apply_related(&current, related_to, &state, false, params)
                }
                UpdateData::RelatedDelta { related_to, delta } => {
                    apply_related(&current, related_to, &delta, true, params)
                }
                _ => None,
            }.ok_or(ContractError::InvalidUpdate)?;
            if validate(&next, params) != Some(true) {
                return Err(ContractError::InvalidUpdate);
            }
            current = next;
        }
        Ok(UpdateModification::valid(State::from(current)))
"""


_SUMMARY = """        })
    }

    fn summarize_state(
        parameters: Parameters<'static>, state: State<'static>,
    ) -> Result<StateSummary<'static>, ContractError> {
        checked(|| {
        let params = parameters.as_ref();
        if validate(&state, params) != Some(true) {
            return Err(ContractError::InvalidState);
        }
        summarize(&state, params).map(StateSummary::from)
            .ok_or(ContractError::InvalidState)
        })
    }

    fn get_state_delta(
        parameters: Parameters<'static>, state: State<'static>,
        summary: StateSummary<'static>,
    ) -> Result<StateDelta<'static>, ContractError> {
        checked(|| {
        let params = parameters.as_ref();
        if validate(&state, params) != Some(true) {
            return Err(ContractError::InvalidState);
        }
        get_delta(&state, &summary, params).map(StateDelta::from)
            .ok_or(ContractError::InvalidState)
        })
    }
}
"""


DELEGATE_ERRORS = """
thread_local! {
    static FAILURE: std::cell::Cell<Option<DelegateError>> =
        const { std::cell::Cell::new(None) };
}

#[allow(dead_code)]
fn delegate_reject<T>(err: DelegateError) -> Option<T> {
    FAILURE.set(Some(err));
    None
}

// Bincode can construct a context without calling DelegateContext::new.
fn check_context(input: &InboundDelegateMsg) -> Result<(), DelegateError> {
    if input.get_context().is_some_and(
        |ctx| ctx.as_ref().len() >= DelegateContext::MAX_SIZE
    ) {
        return Err(DelegateError::Deser("Invalid context length".into()));
    }
    Ok(())
}

fn delegate_result<T>(run: impl FnOnce() -> Option<T>)
    -> Result<T, DelegateError> {
    FAILURE.set(None);
    let output = run();
    match FAILURE.take() {
        Some(error) => Err(error),
        None => output.ok_or_else(||
            DelegateError::Other("Invalid input".into())),
    }
}
"""


def delegate(host: bool) -> str:
    """Pass the context only to delegates that request it."""
    extra = ", _ctx, _origin" if host else ""
    return DELEGATE_ERRORS + """use freenet_stdlib::prelude::*;

struct PythonDelegate;

#[delegate]
impl DelegateInterface for PythonDelegate {
    fn process(
        _ctx: &mut DelegateCtx, parameters: Parameters<'static>,
        _origin: Option<MessageOrigin>, message: InboundDelegateMsg,
    ) -> Result<Vec<OutboundDelegateMsg>, DelegateError> {
        check_context(&message)?;
        match message {
            InboundDelegateMsg::ApplicationMessage(mut msg) => {
                msg.payload =
                    delegate_result(|| process_message(
                        &msg.payload, parameters.as_ref()%s))?;
                Ok(vec![msg.processed(true).into()])
            }
            _ => Ok(Vec::new()),
        }
    }
}
""" % extra


DELEGATE = delegate(False)
