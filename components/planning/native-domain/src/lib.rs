use std::ffi::{CString, c_char};
use std::panic::{AssertUnwindSafe, catch_unwind};
use serde::de::DeserializeOwned;
use serde::Serialize;
use serde_json::{Value, json};
use yichen_contracts::*;

#[path = "../../current/crates/yichen-planning/src/error.rs"]
mod error;
#[path = "../../current/crates/yichen-planning/src/calendar.rs"]
mod calendar;
#[path = "../../current/crates/yichen-planning/src/finance.rs"]
mod finance;
#[path = "../../current/crates/yichen-planning/src/mutation.rs"]
mod mutation;
mod recurrence { include!(concat!(env!("OUT_DIR"), "/recurrence_pure.rs")); }
mod finance_validation { include!(concat!(env!("OUT_DIR"), "/finance_validation.rs")); }
mod finance_mobile;
mod task_tree;
pub use error::{PlanningError, PlanningErrorKind};

fn decode<T: DeserializeOwned>(value: Value) -> Result<T, PlanningError> {
    serde_json::from_value(value).map_err(|_| PlanningError::invalid("payload"))
}
fn encode(value: impl Serialize) -> Result<Value, PlanningError> {
    serde_json::to_value(value).map_err(|_| PlanningError::new(PlanningErrorKind::StorageIntegrity))
}
fn normalize(operation: &str, payload: Value) -> Result<Value, PlanningError> {
    if !payload.is_object() { return Err(PlanningError::invalid("payload")); }
    for field in ["owner_id", "owner_person_id", "workspace_id", "actor_id", "native_principal_id", "actor_external_id"] {
        if payload.get(field).is_some() { return Err(PlanningError::invalid("payload.scope")); }
    }
    macro_rules! request {
        ($ty:ty) => {{ let request: $ty = decode(payload)?; request.validate()?; encode(request) }};
    }
    match operation {
        "planning.inspect" => request!(PlanningInspectRequest),
        "planning.calendar.list" => request!(PlanningCalendarListRequest),
        "planning.items.list" => request!(PlanningItemsListRequest),
        "planning.item.get" => request!(PlanningItemGetRequest),
        "planning.task.tree.get" => request!(PlanningTaskTreeGetRequest),
        "planning.task.tree.create" => task_tree::normalize(payload),
        "planning.operation.get" | "planning.schedule.operation.get" | "planning.finance.operation.get" | "planning.finance.category.operation.get" | "planning.finance.budget.defaults.operation.get" | "planning.task.tree.operation.get" => request!(PlanningOperationGetRequest),
        "planning.event.create" => request!(PlanningEventCreateRequest),
        "planning.event.update" => request!(PlanningEventUpdateRequest),
        "planning.task.create" => request!(PlanningTaskCreateRequest),
        "planning.task.update" => request!(PlanningTaskUpdateRequest),
        "planning.task.complete" => request!(PlanningTaskCompleteRequest),
        "planning.archive" => request!(PlanningArchiveRequest),
        "planning.restore" => request!(PlanningRestoreRequest),
        "planning.item.delete" => request!(PlanningItemDeleteRequest),
        "planning.local_time.resolve" => request!(PlanningLocalTimeResolveRequest),
        "planning.recurrence.set" => request!(PlanningRecurrenceSetRequest),
        "planning.recurrence.state" => request!(PlanningRecurrenceStateRequest),
        "planning.recurrence.list" => request!(PlanningRecurrenceListRequest),
        "planning.recurrence.preview" => request!(PlanningRecurrencePreviewRequest),
        "planning.occurrence.change" => request!(PlanningOccurrenceChangeRequest),
        "planning.finance.settings.get" if payload.as_object().is_some_and(|v| v.is_empty()) => Ok(payload),
        "planning.finance.settings.update" => request!(PlanningFinanceSettingsUpdateRequest),
        "planning.finance.record.create" => request!(PlanningFinanceRecordCreateRequest),
        "planning.finance.record.update" => request!(PlanningFinanceRecordUpdateRequest),
        "planning.finance.records.list" => {
            let request: PlanningFinanceRecordsListRequest = decode(payload)?;
            request.validate()?; finance_filter(request.filter())?; encode(request)
        },
        "planning.finance.get" => request!(PlanningFinanceGetRequest),
        "planning.finance.archive" => request!(PlanningFinanceArchiveRequest),
        "planning.finance.restore" => request!(PlanningFinanceRestoreRequest),
        "planning.finance.budget.create" => request!(PlanningBudgetCreateRequest),
        "planning.finance.budget.update" => request!(PlanningBudgetUpdateRequest),
        "planning.finance.budget.defaults.get" => finance_mobile::budget_defaults_get(payload),
        "planning.finance.budget.defaults.save" => finance_mobile::budget_defaults_save(payload),
        "planning.finance.budgets.list" => {
            let request: PlanningBudgetsListRequest = decode(payload)?;
            request.validate()?; finance_filter(request.filter())?; encode(request)
        },
        "planning.finance.statistics" => {
            let request: PlanningFinanceStatisticsRequest = decode(payload)?;
            request.validate()?; finance_filter(request.filter())?; encode(request)
        },
        "planning.finance.categories" => finance_mobile::categories(payload),
        "planning.finance.category.save" => finance_mobile::category_save(payload),
        "planning.finance.projection" => finance_mobile::projection(payload),
        _ => Err(PlanningError::invalid("operation")),
    }
}

fn item_mutation(operation: &str, request: Value) -> Result<mutation::Mutation, PlanningError> {
    use mutation::Mutation;
    Ok(match operation {
        "planning.event.create" => Mutation::EventCreate(decode(request)?),
        "planning.event.update" => Mutation::EventUpdate(decode(request)?),
        "planning.task.create" => Mutation::TaskCreate(decode(request)?),
        "planning.task.update" => Mutation::TaskUpdate(decode(request)?),
        "planning.task.complete" => Mutation::TaskComplete(decode(request)?),
        "planning.archive" => Mutation::ItemArchive(decode(request)?),
        "planning.restore" => Mutation::ItemRestore(decode(request)?),
        "planning.item.delete" => Mutation::ItemDelete(decode(request)?),
        _ => return Err(PlanningError::invalid("operation")),
    })
}

fn finance_filter(filter: PlanningFinanceFilter) -> Result<PlanningFinanceFilter, PlanningError> {
    filter.validate()?;
    calendar::resolve_range(&filter.range)?;
    let start = calendar::date(&filter.range.start_date, "range.start_date")?;
    let end = calendar::date(&filter.range.end_date, "range.end_date")?;
    if end.signed_duration_since(start).num_days() > 3660 { return Err(PlanningError::invalid("range.maximum_days")); }
    if let Some(currency) = &filter.effective_currency { finance::currency_exponent(currency)?; }
    Ok(filter)
}

fn process(input: Value) -> Result<Value, PlanningError> {
    let operation = input.get("operation").and_then(Value::as_str).ok_or_else(|| PlanningError::invalid("operation"))?;
    let payload = input.get("payload").cloned().unwrap_or(Value::Null);
    match operation {
        "validate" => normalize(input.get("command").and_then(Value::as_str).ok_or_else(|| PlanningError::invalid("command"))?, payload),
        "local_time" => encode(calendar::resolve_local_time(decode(payload)?)?),
        "finance_filter" => encode(finance_filter(decode(payload)?)?),
        "budget_defaults_validate" => finance_mobile::budget_defaults_value(payload),
        "local_date" => {
            let now = payload.get("now").and_then(Value::as_u64).ok_or_else(|| PlanningError::invalid("now"))?;
            let zone = payload.get("time_zone").and_then(Value::as_str).ok_or_else(|| PlanningError::invalid("time_zone"))?;
            encode(finance::record_date(now, None, zone)?)
        }
        "schedule_expired" => {
            let schedule: PlanningSchedule = decode(payload.get("schedule").cloned().unwrap_or(Value::Null))?;
            calendar::validate_schedule(&schedule)?;
            let now = payload.get("now").and_then(Value::as_u64).ok_or_else(|| PlanningError::invalid("now"))?;
            let expired = match &schedule {
                PlanningSchedule::AllDay { end_date, .. } => {
                    let local_date = payload.get("local_date").and_then(Value::as_str).ok_or_else(|| PlanningError::invalid("local_date"))?;
                    calendar::date(end_date, "schedule.end_date")? <= calendar::date(local_date, "local_date")?
                }
                PlanningSchedule::Timed { end_unix_ms, time_zone, .. } => {
                    let zone = calendar::zone(time_zone)?;
                    let last = chrono::DateTime::from_timestamp_millis(end_unix_ms - 1).ok_or_else(|| PlanningError::invalid("schedule"))?.with_timezone(&zone).date_naive();
                    let today = finance::record_date(now, None, time_zone)?;
                    last < calendar::date(&today, "local_date")?
                }
            };
            encode(expired)
        }
        "occurrence_archive" => {
            let mut value: PlanningOccurrence = decode(payload.get("occurrence").cloned().unwrap_or(Value::Null))?;
            let zone = payload.get("time_zone").and_then(Value::as_str).ok_or_else(|| PlanningError::invalid("time_zone"))?;
            let now: Option<u64> = decode(payload.get("as_of").cloned().unwrap_or(Value::Null))?;
            recurrence::archive_occurrence(&mut value, zone, now)?;
            encode(value)
        }
        "local_midnight" => {
            let now = payload.get("now").and_then(Value::as_u64).ok_or_else(|| PlanningError::invalid("now"))?;
            let zone = payload.get("time_zone").and_then(Value::as_str).ok_or_else(|| PlanningError::invalid("time_zone"))?;
            encode(recurrence::archive_midnight(now, zone)?)
        }
        "resolve_range" => {
            let range = calendar::resolve_range(&decode(payload)?)?;
            Ok(json!({"start_ms": range.start_ms, "end_ms": range.end_ms}))
        }
        "item_mutation" => {
            let command = payload.get("command").and_then(Value::as_str).ok_or_else(|| PlanningError::invalid("command"))?;
            let request = payload.get("request").cloned().ok_or_else(|| PlanningError::invalid("request"))?;
            let now = payload.get("now").and_then(Value::as_u64).ok_or_else(|| PlanningError::invalid("now"))?;
            let current: Option<PlanningItem> = decode(payload.get("current").cloned().unwrap_or(Value::Null))?;
            encode(item_mutation(command, request)?.apply(now, current.as_ref())?)
        }
        "projection" => {
            let item: PlanningItem = decode(payload)?;
            calendar::validate_item(&item)?;
            let p = calendar::projection(&item)?;
            Ok(json!({"start_date":p.start_date,"end_date":p.end_date,"start_ms":p.start_ms,"end_ms":p.end_ms,"sort_value":p.sort_value}))
        }
        "preview" => encode(recurrence::preview_recurrence(decode(payload)?)?),
        "definition" => { let value = decode(payload)?; recurrence::validate_definition(&value)?; encode(value) }
        "bounds" => {
            let schedule = decode(payload.get("schedule").cloned().unwrap_or(Value::Null))?;
            let zone = payload.get("time_zone").and_then(Value::as_str).ok_or_else(|| PlanningError::invalid("time_zone"))?;
            let (start,end) = recurrence::schedule_bounds(&schedule, zone)?;
            Ok(json!({"start_ms": start, "end_ms":end}))
        }
        "expand" => {
            let definition = decode(payload.get("definition").cloned().unwrap_or(Value::Null))?;
            let lower = payload.get("lower").and_then(Value::as_i64).ok_or_else(|| PlanningError::invalid("lower"))?;
            let upper = payload.get("upper").and_then(Value::as_i64).ok_or_else(|| PlanningError::invalid("upper"))?;
            let limit = payload.get("limit").and_then(Value::as_u64).filter(|n| *n>0 && *n<=11001).ok_or_else(|| PlanningError::invalid("limit"))?;
            let value = recurrence::expand_recurrence(&definition,lower,upper,limit as usize)?;
            Ok(json!({"schedules":value.schedules,"has_more":value.has_more,"warning_codes":value.warning_codes}))
        }
        "occurrence_id" => {
            let id = payload.get("series_id").and_then(Value::as_str).ok_or_else(|| PlanningError::invalid("series_id"))?;
            let schedule = decode(payload.get("schedule").cloned().unwrap_or(Value::Null))?;
            encode(recurrence::occurrence_id(id,&schedule)?)
        }
        "money" => {
            let m = finance::money(&decode(payload)?)?;
            let exponent = finance::currency_exponent(&m.currency)?;
            let scaled = finance::scaled_amount(&m.amount,exponent,true)?;
            Ok(json!({"money":m,"exponent":exponent,"scaled":scaled.to_string()}))
        }
        "format_amount" => {
            let code = payload.get("currency").and_then(Value::as_str).ok_or_else(|| PlanningError::invalid("currency"))?;
            let scaled = payload.get("scaled").and_then(Value::as_str).ok_or_else(|| PlanningError::invalid("scaled"))?.parse::<i128>().map_err(|_| PlanningError::invalid("scaled"))?;
            encode(finance::formatted_amount(scaled,finance::currency_exponent(code)?))
        }
        "record_date" => {
            let now = payload.get("now").and_then(Value::as_u64).ok_or_else(|| PlanningError::invalid("now"))?;
            let provided = payload.get("date").and_then(Value::as_str);
            let zone = payload.get("time_zone").and_then(Value::as_str).ok_or_else(|| PlanningError::invalid("time_zone"))?;
            encode(finance::record_date(now,provided,zone)?)
        }
        "finance_validate" => {
            let kind = input.get("kind").and_then(Value::as_str).ok_or_else(|| PlanningError::invalid("kind"))?;
            finance_validation::validate(kind, payload)?;
            Ok(Value::Null)
        }
        "tool_package" => Ok(json!({"tools":[],"retired":true})),
        "tool_catalog_branch" => {
            let branch = payload.get("branch").and_then(Value::as_str).unwrap_or("root");
            if !matches!(branch, "root" | "calendar" | "finance") { return Err(PlanningError::invalid("branch")); }
            Ok(json!({"tools":[],"retired":true}))
        }
        _ => Err(PlanningError::invalid("operation")),
    }
}

fn response(input: &[u8]) -> Vec<u8> {
    let result = serde_json::from_slice(input).map_err(|_| PlanningError::invalid("payload")).and_then(process);
    let output = match result {
        Ok(data) => json!({"ok":true,"data":data}),
        Err(error) => json!({"ok":false,"code":error.code(),"field":error.field(),"current_revision":error.current_revision()}),
    };
    serde_json::to_vec(&output).unwrap_or_else(|_| b"{\"ok\":false,\"code\":\"planning.storage_integrity\"}".to_vec())
}

/// The caller owns input for this call and must free the returned C string once.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn yichen_planning_domain_call(input: *const u8, length: usize) -> *mut c_char {
    if input.is_null() || length == 0 || length > 2*1024*1024 { return std::ptr::null_mut(); }
    let bytes = unsafe { std::slice::from_raw_parts(input,length) };
    let output = catch_unwind(AssertUnwindSafe(|| response(bytes))).unwrap_or_else(|_| b"{\"ok\":false,\"code\":\"planning.storage_integrity\"}".to_vec());
    CString::new(output).map(CString::into_raw).unwrap_or(std::ptr::null_mut())
}
#[unsafe(no_mangle)]
pub unsafe extern "C" fn yichen_planning_domain_free(value: *mut c_char) {
    if !value.is_null() { drop(unsafe { CString::from_raw(value) }); }
}

#[cfg(test)]
mod bridge_tests {
    use super::*;
    #[test]
    fn boundary_uses_original_validation_and_never_accepts_scope_claims() {
        let value = response(br#"{"operation":"validate","command":"planning.task.create","payload":{"mutation_id":"m","title":"t","notes":"","task_date":null,"parent_task_id":null}}"#);
        assert_eq!(serde_json::from_slice::<Value>(&value).expect("response")["ok"],true);
        assert!(normalize("planning.task.create",json!({"workspace_id":"forged"})).is_err());
        assert!(normalize("planning.plan.create",json!({})).is_err());
        assert!(normalize("planning.reminder.create",json!({})).is_err());
    }
    #[test]
    fn explicit_free_owns_only_its_returned_buffer() {
        let input = br#"{"operation":"money","payload":{"currency":"JPY","amount":"1"}}"#;
        unsafe {
            let result = yichen_planning_domain_call(input.as_ptr(), input.len());
            assert!(!result.is_null());
            yichen_planning_domain_free(result);
            yichen_planning_domain_free(std::ptr::null_mut());
            assert!(yichen_planning_domain_call(std::ptr::null(),0).is_null());
        }
    }
    #[test]
    fn old_tool_catalog_is_explicitly_retired_without_write_descriptors() {
        let retired = json!({"tools":[],"retired":true});
        assert_eq!(process(json!({"operation":"tool_package"})).unwrap(), retired);
        for branch in ["root", "calendar", "finance"] {
            assert_eq!(process(json!({"operation":"tool_catalog_branch","payload":{"branch":branch}})).unwrap(), retired);
        }
    }
}
