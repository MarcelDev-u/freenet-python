use freenet_stdlib::prelude::*;
use std::collections::HashMap;

fn main() {
    let id = ContractInstanceId::new([42; 32]);
    let state = || State::from(vec![0, 255]);
    let delta = || StateDelta::from(vec![7]);
    let updates = vec![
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
    ];
    let related = RelatedContracts::from(HashMap::from([(id, Some(state()))]));
    let mut frames = vec![];
    macro_rules! result {
        ($kind:expr, $value:expr) => {
            frames.push((
                $kind,
                bincode::serialize(&Ok::<_, ContractError>($value)).unwrap(),
            ))
        };
    }
    result!(0, ValidateResult::Valid);
    result!(0, ValidateResult::Invalid);
    result!(0, ValidateResult::RequestRelated(vec![id, id]));
    result!(1, false);
    result!(1, true);
    result!(2, UpdateModification::valid(state()));
    let mut pending = vec![];
    for mode in [RelatedMode::StateOnce, RelatedMode::StateThenSubscribe] {
        pending.push(RelatedContract {
            contract_instance_id: id,
            mode,
        });
    }
    result!(2, UpdateModification::requires(pending).unwrap());
    result!(3, StateSummary::from(vec![0, 255]));
    result!(4, delta());
    for error in [
        ContractError::Deser("ż".into()),
        ContractError::InvalidUpdate,
        ContractError::InvalidUpdateWithInfo { reason: "".into() },
        ContractError::InvalidState,
        ContractError::InvalidDelta,
        ContractError::Other("bad".into()),
    ] {
        frames.push((
            2,
            bincode::serialize(&Err::<UpdateModification, _>(error)).unwrap(),
        ));
    }
    println!(
        "{}",
        serde_json::json!([
            bincode::serialize(&updates).unwrap(),
            bincode::serialize(&related).unwrap(),
            frames
        ])
    );
}
