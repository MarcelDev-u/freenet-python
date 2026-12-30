// Run with freenet-stdlib 0.12.4, bincode 1 and serde_json 1.
use freenet_stdlib::{client_api::*, prelude::*};
use std::collections::BTreeMap;

fn main() {
    let mut frames = BTreeMap::new();
    let mut save = |name, bytes: Vec<u8>| {
        let hex: String = bytes.iter().map(|b| format!("{b:02x}")).collect();
        frames.insert(name, hex);
    };
    let params = Parameters::from(vec![1]);
    let wrapped = WrappedContract::new(ContractCode::from(vec![2]).into(), params.clone());
    let key = *wrapped.key();
    let contract = ContractContainer::Wasm(ContractWasmAPIVersion::V1(wrapped));
    let state = WrappedState::from(vec![3]);
    let id = ContractInstanceId::new([4; 32]);
    let mut related = RelatedContracts::new();
    related.missing(vec![id]);
    let change = UpdateData::RelatedStateAndDelta {
        related_to: id,
        state: vec![5].into(),
        delta: vec![6].into(),
    };
    let code = DelegateCode::from(vec![2]);
    let delegate = Delegate::from((&code, &params));
    let delegate_key = delegate.key().clone();
    let app = ApplicationMessage::new(vec![10])
        .with_context(DelegateContext::new(vec![11]))
        .processed(true);

    let mut request = |name, value: ClientRequest| save(name, bincode::serialize(&value).unwrap());
    request(
        "put",
        ClientRequest::ContractOp(ContractRequest::Put {
            contract: contract.clone(),
            state: state.clone(),
            related_contracts: related,
            subscribe: true,
            blocking_subscribe: true,
        }),
    );
    request(
        "get",
        ClientRequest::ContractOp(ContractRequest::Get {
            key: id,
            return_contract_code: true,
            subscribe: true,
            blocking_subscribe: false,
        }),
    );
    request(
        "update",
        ClientRequest::ContractOp(ContractRequest::Update {
            key,
            data: change.clone(),
        }),
    );
    request(
        "subscribe",
        ClientRequest::ContractOp(ContractRequest::Subscribe {
            key: id,
            summary: Some(vec![9].into()),
        }),
    );
    request(
        "unsubscribe",
        ClientRequest::ContractOp(ContractRequest::Unsubscribe { key: id }),
    );
    request(
        "register",
        ClientRequest::DelegateOp(DelegateRequest::RegisterDelegate {
            delegate: DelegateContainer::Wasm(DelegateWasmAPIVersion::V1(delegate)),
            cipher: [0; 32],
            nonce: [0; 24],
        }),
    );
    request(
        "messages",
        ClientRequest::DelegateOp(DelegateRequest::ApplicationMessages {
            key: delegate_key.clone(),
            params,
            inbound: vec![
                InboundDelegateMsg::ApplicationMessage(app.clone()),
                InboundDelegateMsg::UserResponse(UserInputResponse {
                    request_id: 501,
                    response: ClientResponse::new(vec![7]),
                    context: DelegateContext::new(vec![8]),
                }),
            ],
        }),
    );
    request(
        "unregister",
        ClientRequest::DelegateOp(DelegateRequest::UnregisterDelegate(delegate_key.clone())),
    );
    request(
        "authenticate",
        ClientRequest::Authenticate {
            token: "abc".into(),
        },
    );
    request("close", ClientRequest::Close);
    request(
        "disconnect",
        ClientRequest::Disconnect {
            cause: Some("done".into()),
        },
    );
    request(
        "peers",
        ClientRequest::NodeQueries(NodeQuery::ConnectedPeers),
    );
    request(
        "subscriptions",
        ClientRequest::NodeQueries(NodeQuery::SubscriptionInfo),
    );
    request(
        "diagnostics",
        ClientRequest::NodeQueries(NodeQuery::NodeDiagnostics {
            config: NodeDiagnosticsConfig::full(),
        }),
    );
    request(
        "hosting",
        ClientRequest::NodeQueries(NodeQuery::NeighborHostingInfo),
    );

    let mut reply = |name, value: HostResponse| {
        let result: Result<_, ClientError> = Ok(value);
        save(name, bincode::serialize(&result).unwrap());
    };
    reply("ok", HostResponse::Ok);
    reply(
        "delegate",
        HostResponse::DelegateResponse {
            key: delegate_key,
            values: vec![
                app.into(),
                OutboundDelegateMsg::RequestUserInput(UserInputRequest {
                    request_id: 501,
                    message: NotificationMessage::try_from(&serde_json::json!(42)).unwrap(),
                    responses: vec![ClientResponse::new(vec![7])],
                }),
                OutboundDelegateMsg::ContextUpdated(DelegateContext::new(vec![8])),
            ],
        },
    );
    let fetched = HostResponse::ContractResponse(ContractResponse::GetResponse {
        key,
        contract: Some(contract.clone()),
        state: state.clone(),
    });
    let body = bincode::serialize(&Ok::<_, ClientError>(fetched)).unwrap();
    reply(
        "get_header",
        HostResponse::StreamHeader {
            stream_id: 7,
            total_bytes: body.len() as u64,
            content: StreamContent::GetResponse {
                key,
                includes_contract: true,
            },
        },
    );
    reply(
        "get_chunk",
        HostResponse::StreamChunk {
            stream_id: 7,
            index: 0,
            total: 1,
            data: body.into(),
        },
    );
    reply(
        "raw_header",
        HostResponse::StreamHeader {
            stream_id: 9,
            total_bytes: 8,
            content: StreamContent::Raw,
        },
    );
    use ContractResponse::*;
    reply(
        "fetched",
        GetResponse {
            key,
            contract: Some(contract),
            state,
        }
        .into(),
    );
    reply("published", PutResponse { key }.into());
    reply(
        "notification",
        UpdateNotification {
            key,
            update: change,
        }
        .into(),
    );
    reply(
        "updated",
        UpdateResponse {
            key,
            summary: vec![9].into(),
        }
        .into(),
    );
    reply(
        "subscribed",
        SubscribeResponse {
            key,
            subscribed: false,
        }
        .into(),
    );
    reply("missing", NotFound { instance_id: id }.into());
    reply(
        "removed",
        UnsubscribeResponse {
            instance_id: id,
            was_subscribed: true,
        }
        .into(),
    );
    println!("{}", serde_json::to_string_pretty(&frames).unwrap());
}
