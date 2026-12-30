use freenet_stdlib::prelude::*;
use std::io::{self, Read, Write};

fn main() {
    let mut raw = Vec::new();
    io::stdin().read_to_end(&mut raw).unwrap();
    let result: Result<Vec<OutboundDelegateMsg>, DelegateError> =
        match serde_json::from_slice::<serde_json::Value>(&raw) {
            Ok(value) => {
                let plain = serde_json::Value::String(String::from_utf8(raw).unwrap());
                Ok(vec![
                    OutboundDelegateMsg::RequestUserInput(UserInputRequest {
                        request_id: 7,
                        message: NotificationMessage::try_from(&value).unwrap(),
                        responses: vec![
                            ClientResponse::new(b"yes".to_vec()),
                            ClientResponse::new(vec![255]),
                        ],
                    }),
                    OutboundDelegateMsg::RequestUserInput(UserInputRequest {
                        request_id: 8,
                        message: NotificationMessage::try_from(&plain).unwrap(),
                        responses: vec![],
                    }),
                ])
            }
            Err(_) => Err(DelegateError::Other("Invalid input".into())),
        };
    io::stdout()
        .write_all(&bincode::serialize(&result).unwrap())
        .unwrap();
}
