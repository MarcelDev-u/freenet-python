use freenet_stdlib::prelude::*;
use std::collections::HashMap;
use InboundDelegateMsg as In;
use OutboundDelegateMsg as Out;

fn main() {
    let id = ContractInstanceId::new([1; 32]);
    let key = DelegateKey::new([2; 32], CodeHash::new([3; 32]));
    let sender = DelegateKey::new([4; 32], CodeHash::new([5; 32]));
    let context = || DelegateContext::new(vec![0, 255]);
    let mut dm = DelegateMessage::new(key.clone(), sender, vec![42]);
    dm.context = context();
    dm.processed = true;
    let app = ApplicationMessage::new(vec![7])
        .with_context(context())
        .processed(true);
    let inputs = vec![
        In::ApplicationMessage(app.clone()),
        In::UserResponse(UserInputResponse {
            request_id: u32::MAX,
            response: ClientResponse::new(vec![8]),
            context: context(),
        }),
        In::GetContractResponse(GetContractResponse {
            contract_id: id,
            state: None,
            context: context(),
        }),
        In::GetContractResponse(GetContractResponse {
            contract_id: id,
            state: Some(vec![].into()),
            context: context(),
        }),
        In::PutContractResponse(PutContractResponse {
            contract_id: id,
            result: Ok(()),
            context: context(),
        }),
        In::UpdateContractResponse(UpdateContractResponse {
            contract_id: id,
            result: Err("ż".into()),
            context: context(),
        }),
        In::SubscribeContractResponse(SubscribeContractResponse {
            contract_id: id,
            result: Err("".into()),
            context: context(),
        }),
        In::ContractNotification(ContractNotification {
            contract_id: id,
            new_state: vec![9].into(),
            context: context(),
        }),
        In::DelegateMessage(dm.clone()),
        In::UnsubscribeContractResponse(UnsubscribeContractResponse {
            contract_id: id,
            result: Ok(()),
            context: context(),
        }),
        In::WakeupFired { tag: vec![10] },
        In::Lifecycle(LifecycleEvent::Installed),
        In::Lifecycle(LifecycleEvent::NodeStarted {
            down_since_ms: None,
        }),
        In::Lifecycle(LifecycleEvent::NodeStarted {
            down_since_ms: Some(u64::MAX),
        }),
    ];
    let code = WrappedContract::new(ContractCode::from(vec![1]).into(), vec![2].into());
    let put = PutContractRequest::new(
        ContractWasmAPIVersion::V1(code).into(),
        vec![3].into(),
        HashMap::from([(id, None)]).into(),
    );
    let mut outputs = vec![
        Out::ApplicationMessage(app),
        Out::RequestUserInput(UserInputRequest {
            request_id: 4,
            message: NotificationMessage::try_from(&serde_json::json!(true)).unwrap(),
            responses: vec![ClientResponse::new(vec![0])],
        }),
        Out::ContextUpdated(context()),
        Out::GetContractRequest(GetContractRequest::new(id)),
        Out::PutContractRequest(put),
        Out::SubscribeContractRequest(SubscribeContractRequest::new(id)),
        Out::SendDelegateMessage(dm),
        Out::UnsubscribeContractRequest(UnsubscribeContractRequest::new(id)),
    ];
    let state = || vec![6].into();
    let delta = || vec![7].into();
    for change in [
        UpdateData::State(state()),
        UpdateData::Delta(delta()),
        UpdateData::StateAndDelta {
            state: state(),
            delta: delta(),
        },
        UpdateData::RelatedState {
            related_to: id,
            state: state(),
        },
        UpdateData::RelatedDelta {
            related_to: id,
            delta: delta(),
        },
        UpdateData::RelatedStateAndDelta {
            related_to: id,
            state: state(),
            delta: delta(),
        },
    ] {
        outputs.push(Out::UpdateContractRequest(UpdateContractRequest::new(
            id, change,
        )));
    }
    for msg in &mut outputs {
        if let Some(ctx) = msg.get_mut_context() {
            *ctx = context();
        }
    }
    let origins = [MessageOrigin::WebApp(id), MessageOrigin::Delegate(key)];
    let results: [Result<Vec<Out>, DelegateError>; 3] = [
        Ok(outputs.clone()),
        Err(DelegateError::Deser("bad".into())),
        Err(DelegateError::Other("ż".into())),
    ];
    macro_rules! frames {
        ($items:expr) => {
            $items
                .iter()
                .map(|m| bincode::serialize(m).unwrap())
                .collect::<Vec<_>>()
        };
    }
    let mut changed_inputs = inputs.clone();
    let mut changed_outputs = outputs.clone();
    for event in &mut changed_inputs {
        if let Some(ctx) = event.get_mut_context() {
            ctx.append(&mut vec![42]);
        }
    }
    for action in &mut changed_outputs {
        if let Some(ctx) = action.get_mut_context() {
            ctx.replace(vec![42]);
        }
    }
    println!(
        "{}",
        serde_json::json!([
            frames!(inputs),
            frames!(outputs),
            frames!(origins),
            frames!(results),
            frames!(changed_inputs),
            frames!(changed_outputs),
            outputs.iter().map(Out::processed).collect::<Vec<_>>(),
        ])
    );
}
