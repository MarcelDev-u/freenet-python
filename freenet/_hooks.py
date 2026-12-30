"""Rust entry points for the Python authoring backends."""

CONTRACT = """use freenet_stdlib::prelude::*;

struct PythonContract;

#[contract]
impl ContractInterface for PythonContract {
    fn validate_state(
        parameters: Parameters<'static>, state: State<'static>,
        _: RelatedContracts<'static>,
    ) -> Result<ValidateResult, ContractError> {
        Ok(if validate(&state, parameters.as_ref()) == Some(true) {
            ValidateResult::Valid
        } else {
            ValidateResult::Invalid
        })
    }

    fn update_state(
        parameters: Parameters<'static>, state: State<'static>,
        updates: Vec<UpdateData<'static>>,
    ) -> Result<UpdateModification<'static>, ContractError> {
        let params = parameters.as_ref();
        if validate(&state, params) != Some(true) {
            return Err(ContractError::InvalidState);
        }
        let mut current = state.into_bytes();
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
                _ => None,
            }.ok_or(ContractError::InvalidUpdate)?;
            if validate(&next, params) != Some(true) {
                return Err(ContractError::InvalidUpdate);
            }
            current = next;
        }
        Ok(UpdateModification::valid(State::from(current)))
    }

    fn summarize_state(
        parameters: Parameters<'static>, state: State<'static>,
    ) -> Result<StateSummary<'static>, ContractError> {
        let params = parameters.as_ref();
        if validate(&state, params) != Some(true) {
            return Err(ContractError::InvalidState);
        }
        summarize(&state, params).map(StateSummary::from)
            .ok_or(ContractError::InvalidState)
    }

    fn get_state_delta(
        parameters: Parameters<'static>, state: State<'static>,
        summary: StateSummary<'static>,
    ) -> Result<StateDelta<'static>, ContractError> {
        let params = parameters.as_ref();
        if validate(&state, params) != Some(true) {
            return Err(ContractError::InvalidState);
        }
        get_delta(&state, &summary, params).map(StateDelta::from)
            .ok_or(ContractError::InvalidState)
    }
}
"""


def delegate(host: bool) -> str:
    """Pass the context only to delegates that request it."""
    extra = ", _ctx, _origin" if host else ""
    return """use freenet_stdlib::prelude::*;

struct PythonDelegate;

#[delegate]
impl DelegateInterface for PythonDelegate {
    fn process(
        _ctx: &mut DelegateCtx, parameters: Parameters<'static>,
        _origin: Option<MessageOrigin>, message: InboundDelegateMsg,
    ) -> Result<Vec<OutboundDelegateMsg>, DelegateError> {
        match message {
            InboundDelegateMsg::ApplicationMessage(mut msg) => {
                msg.payload =
                    process_message(&msg.payload, parameters.as_ref()%s)
                    .ok_or_else(|| {
                        DelegateError::Other("Invalid input".into())
                    })?;
                Ok(vec![msg.processed(true).into()])
            }
            _ => Ok(Vec::new()),
        }
    }
}
""" % extra


DELEGATE = delegate(False)
