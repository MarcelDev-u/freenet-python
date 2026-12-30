use freenet_stdlib::prelude::*;
use std::io::{self, Read, Write};

fn reply(payload: &[u8], context: &[u8]) -> OutboundDelegateMsg {
    ApplicationMessage::new(payload.to_vec())
        .with_context(DelegateContext::new(context.to_vec()))
        .processed(true)
        .into()
}

fn main() {
    let mut raw = Vec::new();
    io::stdin().read_to_end(&mut raw).unwrap();
    let input: InboundDelegateMsg = bincode::deserialize(&raw).unwrap();
    let context = input.get_context().unwrap().as_ref();
    let echo = std::env::args().nth(1).as_deref() == Some("echo");
    let result: Result<Vec<OutboundDelegateMsg>, DelegateError> = match input {
        InboundDelegateMsg::ApplicationMessage(ref msg) if echo => {
            Ok(vec![reply(&msg.payload, context)])
        }
        InboundDelegateMsg::ApplicationMessage(ref msg)
            if msg.payload.len() >= DelegateContext::MAX_SIZE =>
        {
            Err(DelegateError::Other("Invalid input".into()))
        }
        InboundDelegateMsg::ApplicationMessage(ref msg) => {
            let status = if msg.processed { b"old" } else { b"new" };
            Ok(vec![
                reply(status, context),
                reply(b"second", &msg.payload),
                reply(b"default", &[]),
                reply(b"return", &[]),
            ])
        }
        InboundDelegateMsg::UserResponse(_) => Ok(vec![reply(b"new", context)]),
        _ => unreachable!(),
    };
    io::stdout()
        .write_all(&bincode::serialize(&result).unwrap())
        .unwrap();
}
