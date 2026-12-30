use freenet_stdlib::{
    contract_composition::*,
    prelude::{ContractError, ContractInstanceId, ValidateResult},
    typed_contract::{MergeResult, RelatedContractsContainer},
};
use freenet_stdlib::{
    prelude::{Parameters, RelatedContracts, State, StateSummary, UpdateData},
    typed_contract::{BincodeEncoder, EncodingAdapter},
};
struct Settings;
impl From<u8> for Settings {
    fn from(_: u8) -> Self {
        Settings
    }
}
impl From<&Settings> for Settings {
    fn from(_: &Settings) -> Self {
        Settings
    }
}
impl From<&Counter> for Amount {
    fn from(_: &Counter) -> Self {
        Amount(0)
    }
}
impl EncodingAdapter for Counter {
    type Parameters = u8;
    type Delta = Amount;
    type Summary = Amount;
    type SelfEncoder = BincodeEncoder<Counter>;
    type ParametersEncoder = BincodeEncoder<u8>;
    type DeltaEncoder = BincodeEncoder<Amount>;
    type SummaryEncoder = BincodeEncoder<Amount>;
}
impl ComponentParameter for Settings {
    fn contract_id(&self) -> Option<ContractInstanceId> {
        Some(ContractInstanceId::new([2; 32]))
    }
}
#[derive(Clone, serde::Serialize, serde::Deserialize)]
struct Counter(u8);
#[derive(Clone, serde::Serialize, serde::Deserialize)]
struct Amount(u8);
impl Mergeable<Amount> for Amount {
    fn merge(&mut self, other: Amount) {
        self.0 += other.0;
    }
}
impl From<&Counter> for Counter {
    fn from(x: &Counter) -> Self {
        x.clone()
    }
}
impl From<&Amount> for Amount {
    fn from(x: &Amount) -> Self {
        x.clone()
    }
}
impl ContractComponent for Counter {
    type Context = NoContext;
    type Parameters = Settings;
    type Summary = Amount;
    type Delta = Amount;
    fn verify<Child: ContractComponent, Ctx>(
        &self,
        _: &Settings,
        _: &Ctx,
        _: &RelatedContractsContainer,
    ) -> Result<ValidateResult, ContractError> {
        Ok(if self.0 <= 100 {
            ValidateResult::Valid
        } else {
            ValidateResult::Invalid
        })
    }
    fn merge(
        &mut self,
        _: &Settings,
        u: &TypedUpdateData<Self>,
        _: &RelatedContractsContainer,
    ) -> MergeResult {
        use TypedUpdateData::*;
        self.0 += match TypedUpdateData::<Counter>::from_other(u) {
            RelatedState { state } => state.0,
            RelatedDelta { delta } => delta.0,
            RelatedStateAndDelta { state, delta } => state.0 + delta.0,
        };
        MergeResult::Success
    }
    fn summarize<T: Mergeable<Amount>>(
        &self,
        _: &Settings,
        s: &mut T,
    ) -> Result<(), ContractError> {
        s.merge(Amount(self.0));
        Ok(())
    }
    fn delta(&self, _: &Settings, s: &Amount) -> Result<Amount, ContractError> {
        Ok(Amount(self.0.saturating_sub(s.0)))
    }
}
fn main() -> Result<(), ContractError> {
    use from_bytes::*;
    let params = || Parameters::from(vec![2]);
    let state = || State::from(vec![4]);
    let valid = inner_validate_state::<Counter, Counter, NoContext>(
        params(),
        state(),
        RelatedContracts::new(),
    )?;
    assert!(matches!(valid, ValidateResult::Valid));
    let updates = vec![
        UpdateData::State(vec![3].into()),
        UpdateData::Delta(vec![4].into()),
        UpdateData::StateAndDelta {
            state: vec![5].into(),
            delta: vec![6].into(),
        },
    ];
    let value = inner_update_state::<Counter, Counter>(params(), state(), updates)?.unwrap_valid();
    let summary = inner_summarize_state::<Counter>(params(), state())?;
    let delta =
        inner_state_delta::<Counter>(params(), value.clone(), StateSummary::from(vec![summary.0]))?;
    use std::io::Write;
    std::io::stdout()
        .write_all(&[value.as_ref()[0], summary.0, delta.0])
        .unwrap();
    Ok(())
}
