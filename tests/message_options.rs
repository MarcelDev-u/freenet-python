use freenet_stdlib::prelude::*;
use std::fs::write;

fn fixture(
    case: &str,
    msg: InboundDelegateMsg,
    result: Result<Vec<OutboundDelegateMsg>, DelegateError>,
) {
    write(case, bincode::serialize(&msg).unwrap()).unwrap();
    write(format!("{case}.out"), bincode::serialize(&result).unwrap()).unwrap();
}

fn main() {
    fixture(
        "bad",
        ApplicationMessage::new(vec![1; 63]).into(),
        Err(DelegateError::Other("Invalid input".into())),
    );
    for (case, done) in [("sent", true), ("pending", false)] {
        let target = DelegateKey::new([1; 32], CodeHash::new([2; 32]));
        let sender = DelegateKey::new([3; 32], CodeHash::new([4; 32]));
        let data = vec![5; 32];
        let id = ContractInstanceId::new([5; 32]);
        let mut input = DelegateMessage::new(target.clone(), sender, data.clone());
        input.processed = done;
        input.context = DelegateContext::new(vec![0, 255]);
        let reply = ApplicationMessage::new([[3; 32], [4; 32], [1; 32], [2; 32]].concat())
            .with_context(input.context.clone());
        let mut get = GetContractRequest::new(id);
        get.context = DelegateContext::new(vec![b'g']);
        get.processed = done;
        let code = WrappedContract::new(
            ContractCode::from(b"code".to_vec()).into(),
            b"p".to_vec().into(),
        );
        let mut put = PutContractRequest::new(
            ContractWasmAPIVersion::V1(code).into(),
            data.clone().into(),
            Default::default(),
        );
        put.context = DelegateContext::new(vec![b'p']);
        put.processed = true;
        let mut update = UpdateContractRequest::new(id, UpdateData::State(vec![b'u'].into()));
        update.context = DelegateContext::new(vec![b'u']);
        update.processed = true;
        let mut delta = UpdateContractRequest::new(id, UpdateData::Delta(vec![b'd'].into()));
        delta.context = DelegateContext::new(vec![b'd']);
        let mut sub = SubscribeContractRequest::new(id);
        sub.context = DelegateContext::new(vec![b's']);
        sub.processed = true;
        let mut unsub = UnsubscribeContractRequest::new(id);
        unsub.context = DelegateContext::new(vec![b'x']);
        unsub.processed = true;
        let empty = DelegateKey::new([0; 32], CodeHash::new([0; 32]));
        let mut out = DelegateMessage::new(target, empty, data);
        out.context = DelegateContext::new(vec![b'm']);
        out.processed = done;
        fixture(
            case,
            InboundDelegateMsg::DelegateMessage(input),
            Ok(vec![
                reply.into(),
                get.into(),
                put.into(),
                update.into(),
                delta.into(),
                sub.into(),
                unsub.into(),
                out.into(),
            ]),
        );
    }
}
