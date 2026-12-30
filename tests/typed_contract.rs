use freenet_stdlib::{prelude::*, typed_contract::*};
use serde::{Deserialize, Serialize};

#[derive(Serialize, Deserialize)]
struct Counter(u16);

impl EncodingAdapter for Counter {
    type Parameters = u8;
    type Delta = u8;
    type Summary = u16;
    type SelfEncoder = JsonEncoder<Self>;
    type ParametersEncoder = BincodeEncoder<u8>;
    type DeltaEncoder = BincodeEncoder<u8>;
    type SummaryEncoder = BincodeEncoder<u16>;
}

impl TypedContract for Counter {
    fn instance_id(p: &u8) -> ContractInstanceId {
        ContractInstanceId::new([*p; 32])
    }

    fn verify(&self, p: u8, _: RelatedContractsContainer) -> Result<ValidateResult, ContractError> {
        Ok(if self.0 <= u16::from(p) {
            ValidateResult::Valid
        } else {
            ValidateResult::Invalid
        })
    }

    fn merge(
        &mut self,
        p: &u8,
        update: TypedUpdateData<Self>,
        related: &RelatedContractsContainer,
    ) -> MergeResult {
        let Ok(Related::Found { state: other }) = related.get::<Self>(p) else {
            let mut pending = RelatedContractsContainer::default();
            pending.request::<Self>(Self::instance_id(p));
            return MergeResult::RequestRelated(pending);
        };
        use TypedUpdateData::*;
        self.0 = match update {
            RelatedState { state } => state.0,
            RelatedDelta { delta } => self.0 + u16::from(delta),
            RelatedStateAndDelta { state, delta } => self.0 + state.0 + u16::from(delta),
        } + other.0;
        MergeResult::Success
    }

    fn summarize(&self, p: u8) -> Result<u16, ContractError> {
        Ok(self.0 + u16::from(p))
    }

    fn delta(&self, _: u8, known: u16) -> Result<u8, ContractError> {
        Ok((self.0 - known) as u8)
    }
}

fn main() -> Result<(), ContractError> {
    let params = || Parameters::from(vec![5]);
    let state = || State::from(b"2".to_vec());
    let updates = vec![
        UpdateData::State(b"3".to_vec().into()),
        UpdateData::Delta(vec![4].into()),
        UpdateData::StateAndDelta {
            state: b"5".to_vec().into(),
            delta: vec![6].into(),
        },
        UpdateData::RelatedState {
            related_to: Counter::instance_id(&5),
            state: b"7".to_vec().into(),
        },
    ];
    let valid = inner_validate_state::<Counter>(params(), state(), RelatedContracts::new())?;
    assert!(matches!(valid, ValidateResult::Valid));
    let missing = inner_update_state::<Counter>(params(), state(), updates[..3].to_vec())?;
    assert_eq!(
        missing.get_related()[0].contract_instance_id,
        Counter::instance_id(&5)
    );
    let merged = inner_update_state::<Counter>(params(), state(), updates)?.unwrap_valid();
    let summary = inner_summarize_state::<Counter>(params(), state())?;
    let delta = inner_state_delta::<Counter>(params(), merged.clone(), summary.clone())?;
    use std::io::Write;
    for output in [merged.as_ref(), summary.as_ref(), delta.as_ref()] {
        std::io::stdout().write_all(output).unwrap();
    }
    Ok(())
}
