"""Generate Rust adapters for a four-argument Python delegate."""

from __future__ import annotations

import ast
import re

from . import _hooks


ACCESSORS = {
    "contract_id": ("bytes", 0, "_input.contract.to_vec()"),
    "succeeded": ("bool", 0, "_input.success"),
    "request_id": ("int", 0, "_input.request_id"),
    "event_processed": ("bool", 0, "_input.processed"),
    "sender_key": ("bytes", 0, "key_bytes(_input.sender)"),
    "target_key": ("bytes", 0, "key_bytes(_input.target)"),
    "down_since_ms": ("int", 0, "_input.down_since.and_then(|ms| "
                      "i64::try_from(ms).ok()).unwrap_or(-1)"),
    "down_since_bytes": ("bytes", 0, "_input.down_since.map(|ms| "
                         "ms.to_le_bytes().to_vec()).unwrap_or_default()"),
    "event_context": ("bytes", 0,
                      "_inbound.get_context().map(|v| v.as_ref().to_vec())"
                      ".unwrap_or_default()"),
    "caller_key": ("bytes", 0,
                   "match &_origin {{ Some(MessageOrigin::Delegate(k)) => "
                   "[k.bytes(), k.code_hash().as_ref()].concat(), "
                   "_ => Vec::new() }}"),
}

# Each statement appends one message to the output batch.
ACTIONS = {
    "reply": (1, "ApplicationMessage::new(({0}).to_vec())"),
    "context_updated": (1, "context_updated({0})?"),
    "send_delegate": (2, "send_delegate({0}, {1})?"),
    "get_contract": (1, "GetContractRequest::new(contract_id({0})?)"),
    "put_contract": (4, "put_contract({0}, {1}, {2}, {3})?"),
    "delta_contract": (2, "UpdateContractRequest::new(contract_id({0})?, "
                       "UpdateData::Delta(({1}).to_vec().into()))"),
    "delta_related": (3, "UpdateContractRequest::new(contract_id({0})?, "
                      "UpdateData::RelatedDelta {{ "
                      "related_to: contract_id({1})?, "
                      "delta: ({2}).to_vec().into() }})"),
    "subscribe": (1, "SubscribeContractRequest::new(contract_id({0})?)"),
    "unsubscribe": (1, "UnsubscribeContractRequest::new(contract_id({0})?)"),
}


PROMPTS = {"ask", "ask_json"}
METHODS = set(ACTIONS) | {"update_contract", "update_related"} | PROMPTS


MESSAGES = METHODS - PROMPTS - {"context_updated"}


def emit(message: str, context: str, processed: str) -> str:
    """Set metadata before conversion to the outbound enum."""
    return (f"{{ let mut msg = {message}; "
            f"msg.context = message_context({context})?; "
            f"msg.processed = {processed}; output.push(msg.into()); }}")


def update(related: bool, args: list[str]) -> str:
    """Select the state variant that matches the optional delta."""
    target, *parts = args
    fields = []
    variant = "State"
    if related:
        variant = "RelatedState"
        fields.append(f"related_to: contract_id({parts.pop(0)})?")
    state = f"({parts[0]}).to_vec().into()"
    fields.append(f"state: {state}")
    if len(parts) == 2:
        variant += "AndDelta"
        fields.append(f"delta: ({parts[1]}).to_vec().into()")
    body = f"({state})"
    if len(fields) > 1:
        body = " { " + ", ".join(fields) + " }"
    return (f"UpdateContractRequest::new(contract_id({target})?, "
            f"UpdateData::{variant}{body})")


def manifest(decorators: list[ast.expr]) -> str:
    """Require an explicit background declaration before requesting access."""
    if not decorators:
        return "#[delegate]"
    call = decorators[0]
    if (len(decorators) != 1 or not isinstance(call, ast.Call)
            or not isinstance(call.func, ast.Name)
            or call.func.id != "background" or call.args):
        raise ValueError("Use @background with named options")
    lifecycle = []
    wakeups = []
    seen = set()
    for option in call.keywords:
        if option.arg in seen:
            raise ValueError("Duplicate background option")
        seen.add(option.arg)
        value = option.value
        if option.arg in ("installed", "node_started"):
            if not isinstance(value, ast.Constant) or value.value is not True:
                raise ValueError("Set the requested lifecycle option to True")
            lifecycle.append("Installed" if option.arg == "installed"
                             else "NodeStarted")
        elif option.arg == "wakeups" and isinstance(value, ast.Dict):
            tags: set[str] = set()
            for key, period in zip(value.keys, value.values):
                if (not isinstance(key, ast.Constant)
                        or not isinstance(key.value, str)
                        or not re.fullmatch("[a-zA-Z][a-zA-Z0-9_]{0,63}",
                                            key.value)
                        or key.value in {"self", "super", "Self", "crate"}
                        or key.value in tags or len(tags) >= 4):
                    raise ValueError("Use up to four unique wakeup names")
                if (not isinstance(period, ast.Constant)
                        or type(period.value) is not int
                        or not 60 <= period.value <= 604800):
                    raise ValueError("Use 60 to 604800 seconds per wakeup")
                tags.add(key.value)
                wakeups.append(f"r#{key.value} = {period.value}")
        else:
            raise ValueError("Use installed, node_started or wakeups")
    if not lifecycle and not wakeups:
        raise ValueError("Select a lifecycle event or a wakeup")
    return ("#[delegate(manifest(capabilities = [Background], "
            f"lifecycle = [{', '.join(lifecycle)}], "
            f"wakeups = [{', '.join(wakeups)}]))]")


ADAPTER = _hooks.DELEGATE_ERRORS + """
use freenet_stdlib::prelude::*;

struct PythonDelegate;

#[derive(Default)]
struct Event<'a> {
    kind: &'static [u8],
    data: &'a [u8],
    contract: &'a [u8],
    sender: Option<&'a DelegateKey>,
    target: Option<&'a DelegateKey>,
    processed: bool,
    success: bool,
    request_id: i64,
    down_since: Option<u64>,
}

impl<'a> Event<'a> {
    fn status(&mut self, kind: &'static [u8], id: &'a ContractInstanceId,
              result: &'a Result<(), String>) {
        self.kind = kind;
        self.contract = id.as_bytes();
        if let Err(error) = result {
            self.success = false;
            self.data = error.as_bytes();
        }
    }

    fn read(msg: &'a InboundDelegateMsg) -> Option<Self> {
        use InboundDelegateMsg as In;
        let mut e = Event {
            success: true, request_id: -1, ..Self::default()
        };
        match msg {
            In::ApplicationMessage(m) => {
                e.kind = b"application";
                e.processed = m.processed;
                e.data = &m.payload;
            }
            In::DelegateMessage(m) => {
                e.kind = b"delegate";
                e.processed = m.processed;
                e.sender = Some(&m.sender);
                e.target = Some(&m.target);
                e.data = &m.payload;
            }
            In::UserResponse(m) => {
                e.kind = b"user";
                e.request_id = m.request_id.into();
                e.data = m.response.bytes();
            }
            In::GetContractResponse(m) => {
                e.kind = b"get";
                e.contract = m.contract_id.as_bytes();
                e.success = m.state.is_some();
                if let Some(state) = &m.state {
                    e.data = state.as_ref();
                }
            }
            In::PutContractResponse(m) =>
                e.status(b"put", &m.contract_id, &m.result),
            In::UpdateContractResponse(m) =>
                e.status(b"update", &m.contract_id, &m.result),
            In::SubscribeContractResponse(m) =>
                e.status(b"subscribe", &m.contract_id, &m.result),
            In::UnsubscribeContractResponse(m) =>
                e.status(b"unsubscribe", &m.contract_id, &m.result),
            In::ContractNotification(m) => {
                e.kind = b"notification";
                e.contract = m.contract_id.as_bytes();
                e.data = m.new_state.as_ref();
            }
            In::WakeupFired { tag } => {
                e.kind = b"wakeup";
                e.data = tag;
            }
            In::Lifecycle(LifecycleEvent::Installed) => e.kind = b"installed",
            In::Lifecycle(LifecycleEvent::NodeStarted { down_since_ms }) => {
                e.kind = b"node_started";
                e.down_since = *down_since_ms;
            }
            _ => return None,
        }
        Some(e)
    }
}

fn contract_id(id: &[u8]) -> Option<ContractInstanceId> {
    Some(ContractInstanceId::new(id.try_into().ok()?))
}

fn put_contract(code: &[u8], params: &[u8], state: &[u8],
                related: Vec<(ContractInstanceId, Option<State<'static>>)>)
    -> Option<PutContractRequest> {
    let mut states = std::collections::HashMap::new();
    for (key, value) in related {
        if states.insert(key, value).is_some() { return None; }
    }
    let contract = WrappedContract::new(
        ContractCode::from(code.to_vec()).into(), params.to_vec().into());
    Some(PutContractRequest::new(
        ContractWasmAPIVersion::V1(contract).into(), state.to_vec().into(),
        states.into()))
}

fn key_bytes(key: Option<&DelegateKey>) -> Vec<u8> {
    key.map(|k| [k.bytes(), k.code_hash().as_ref()].concat())
        .unwrap_or_default()
}

fn send_delegate(key: &[u8], payload: &[u8]) -> Option<DelegateMessage> {
    let target = DelegateKey::new(key.get(..32)?.try_into().ok()?,
                                  CodeHash::try_from(key.get(32..)?).ok()?);
    // The host replaces this placeholder with the actual sender.
    let sender = DelegateKey::new([0; 32], CodeHash::new([0; 32]));
    Some(DelegateMessage::new(target, sender, payload.to_vec()))
}

fn message_context(data: &[u8]) -> Option<DelegateContext> {
    if data.len() >= DelegateContext::MAX_SIZE { return None; }
    Some(DelegateContext::new(data.to_vec()))
}

fn context_updated(data: &[u8]) -> Option<OutboundDelegateMsg> {
    message_context(data).map(OutboundDelegateMsg::ContextUpdated)
}

fn ask(id: i64, text: &[u8], choices: Vec<ClientResponse<'static>>)
    -> Option<OutboundDelegateMsg> {
    let text = std::str::from_utf8(text).ok()?;
    prompt(id, serde_json::Value::String(text.into()), choices)
}

fn ask_json(id: i64, data: &[u8], choices: Vec<ClientResponse<'static>>)
    -> Option<OutboundDelegateMsg> {
    prompt(id, serde_json::from_slice(data).ok()?, choices)
}

fn prompt(id: i64, prompt: serde_json::Value,
          choices: Vec<ClientResponse<'static>>)
    -> Option<OutboundDelegateMsg> {
    Some(OutboundDelegateMsg::RequestUserInput(UserInputRequest {
        request_id: id.try_into().ok()?,
        message: NotificationMessage::try_from(&prompt).ok()?,
        responses: choices,
    }))
}
"""


POCKET_FAILURE = """
        if n < -2 && !ptr.is_null() {
            let raw = std::slice::from_raw_parts(ptr, (-2 - n) as usize);
            let text = std::str::from_utf8(&raw[1..]).ok()?.to_owned();
            return delegate_reject(match raw[0] {
                0 => DelegateError::Deser(text),
                1 => DelegateError::Other(text),
                _ => return None,
            });
        }"""


ENTRY = """
impl DelegateInterface for PythonDelegate {
    fn process(
        ctx: &mut DelegateCtx, params: Parameters<'static>,
        origin: Option<MessageOrigin>, inbound: InboundDelegateMsg,
    ) -> Result<Vec<OutboundDelegateMsg>, DelegateError> {
        check_context(&inbound)?;
        let Some(input) = Event::read(&inbound) else {
            return Ok(Vec::new());
        };
        delegate_result(|| process_event(
            ctx, params.as_ref(), origin, &inbound, input))
    }
}

fn process_event(ctx: &mut DelegateCtx, _params: &[u8],
                 _origin: Option<MessageOrigin>, _inbound: &InboundDelegateMsg,
                 _input: Event) -> Option<Vec<OutboundDelegateMsg>> {
    let mut output: Vec<OutboundDelegateMsg> = Vec::new();
"""
