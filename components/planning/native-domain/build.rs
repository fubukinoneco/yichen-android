use std::{env, fs, path::PathBuf};

fn main() {
    let original = PathBuf::from("../current/crates/yichen-planning/src/recurrence.rs");
    println!("cargo:rerun-if-changed={}", original.display());
    let source = fs::read_to_string(&original).expect("immutable recurrence snapshot");
    let start = source.find("#[derive(Clone, Serialize, Deserialize)]").expect("recurrence definition boundary");
    let end = source.find("impl PostgresPlanningService {").expect("storage boundary");
    let tests = source.rfind("#[cfg(test)]").expect("original pure recurrence tests");
    let header = r#"
use std::collections::BTreeSet;
use std::panic::{AssertUnwindSafe, catch_unwind};
use chrono::{DateTime, Datelike, LocalResult, TimeZone, Timelike};
use rrule::{Frequency, NWeekday, RRule, RRuleSet, Weekday};
use serde::{Deserialize, Serialize};
use sha2::{Digest, Sha256};
use yichen_contracts::{PlanningRecurrencePreviewRequest, PlanningRecurrencePreviewResult,
    PlanningRecurrenceRule, PlanningRepeatFrequency, PlanningSchedule, PlanningWeekday,
    PlanningOccurrence, PlanningOccurrenceStatus, PlanningItemKind};
use crate::calendar::{date, resolve_range, validate_schedule, zone};
use crate::{PlanningError, PlanningErrorKind};
fn integrity() -> PlanningError { PlanningError::new(PlanningErrorKind::StorageIntegrity) }
fn signed(value: u64) -> Result<i64, PlanningError> { i64::try_from(value).map_err(|_| integrity()) }
"#;
    // Only the platform imports change. All recurrence functions and their
    // original tests are verbatim; no PostgreSQL store code is compiled.
    let archive_start = source.find("fn local_midnight(").expect("archive helper boundary");
    let archive_end = source[archive_start..].find("fn decode<").map(|offset| archive_start + offset).expect("storage decoder boundary");
    let wrapper = "pub(crate) fn archive_occurrence(value: &mut PlanningOccurrence, zone: &str, now: Option<u64>) -> Result<(), PlanningError> { apply_archive_status(value, zone, now) }\npub(crate) fn archive_midnight(now: u64, zone: &str) -> Result<i64, PlanningError> { local_midnight(now, zone) }";
    let pure = format!("{header}\n{}\n{}\n{wrapper}\n{}", &source[start..end], &source[archive_start..archive_end], &source[tests..]);
    assert!(!pure.contains("postgres::") && !pure.contains("PostgresPlanningService"));
    let output = PathBuf::from(env::var_os("OUT_DIR").expect("Cargo output directory"));
    fs::write(output.join("recurrence_pure.rs"), pure).expect("isolated generated domain source");
    let finance_path = PathBuf::from("../current/crates/yichen-planning/src/finance_store.rs");
    println!("cargo:rerun-if-changed={}", finance_path.display());
    let finance = fs::read_to_string(finance_path).expect("immutable finance snapshot");
    let start = finance.find("fn validate_times(").expect("finance pure validation boundary");
    let end = finance.find("fn budget_status(").expect("finance storage boundary");
    let header = r#"
use yichen_contracts::*;
use crate::finance::{currency_exponent, money, manual_conversion, valid_date};
use crate::{PlanningError, PlanningErrorKind};
fn integrity() -> PlanningError { PlanningError::new(PlanningErrorKind::StorageIntegrity) }
pub(crate) fn validate(kind: &str, payload: serde_json::Value) -> Result<(), PlanningError> {
    macro_rules! typed { ($ty:ty, $validator:ident) => {{
        let value: $ty = serde_json::from_value(payload).map_err(|_| integrity())?;
        $validator(&value)
    }}; }
    match kind {
        "record" => typed!(PlanningFinanceRecord, validate_record),
        "budget" => typed!(PlanningBudget, validate_budget),
        "receipt" => typed!(PlanningFinanceOperationReceipt, validate_receipt),
        _ => Err(integrity()),
    }
}
"#;
    let pure = format!("{header}\n{}", &finance[start..end]);
    assert!(!pure.contains("postgres::") && !pure.contains("Transaction"));
    fs::write(output.join("finance_validation.rs"), pure).expect("isolated original finance validators");
}
