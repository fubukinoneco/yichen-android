//! Android-owned finance extensions keep the derived desktop contract compatible.

use serde::{Deserialize, Serialize};
use serde_json::Value;
use yichen_contracts::{PlanningFinanceCategoriesRequest, PlanningFinanceProjectionRequest, PlanningOperationGetRequest};

use crate::{PlanningError, decode, encode, finance, finance_filter};

#[derive(Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
struct BudgetDefaultsGetRequest {
    currency: String,
}

#[derive(Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
struct BudgetDefaultsSaveRequest {
    mutation_id: String,
    currency: String,
    monthly_amount: String,
    expected_revision: u64,
}

#[derive(Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
struct BudgetDefaults {
    currency: String,
    monthly_amount: String,
    revision: u64,
    updated_at_unix_ms: Option<u64>,
}

fn nonnegative_amount(currency: &str, amount: &str) -> Result<String, PlanningError> {
    let exponent = finance::currency_exponent(currency)?;
    let whole = amount.split('.').next().unwrap_or("");
    if whole.is_empty() || whole.len() > 18 || !whole.bytes().all(|value| value.is_ascii_digit()) {
        return Err(PlanningError::invalid("monthly_amount"));
    }
    let scaled = finance::scaled_amount(amount, exponent, false)
        .map_err(|_| PlanningError::invalid("monthly_amount"))?;
    if scaled < 0 { return Err(PlanningError::invalid("monthly_amount")); }
    Ok(finance::formatted_amount(scaled, exponent))
}

pub(crate) fn budget_defaults_get(payload: Value) -> Result<Value, PlanningError> {
    let request: BudgetDefaultsGetRequest = decode(payload)?;
    finance::currency_exponent(&request.currency)?;
    encode(request)
}

pub(crate) fn budget_defaults_save(payload: Value) -> Result<Value, PlanningError> {
    let mut request: BudgetDefaultsSaveRequest = decode(payload)?;
    PlanningOperationGetRequest { mutation_id: request.mutation_id.clone() }.validate()?;
    if request.expected_revision >= i64::MAX as u64 {
        return Err(PlanningError::invalid("expected_revision"));
    }
    request.monthly_amount = nonnegative_amount(&request.currency, &request.monthly_amount)?;
    encode(request)
}

pub(crate) fn budget_defaults_value(payload: Value) -> Result<Value, PlanningError> {
    let mut value: BudgetDefaults = decode(payload)?;
    value.monthly_amount = nonnegative_amount(&value.currency, &value.monthly_amount)?;
    if value.revision > i64::MAX as u64
        || (value.revision == 0 && (value.updated_at_unix_ms.is_some()
            || value.monthly_amount.bytes().any(|byte| byte.is_ascii_digit() && byte != b'0')))
        || (value.revision > 0 && !value.updated_at_unix_ms.is_some_and(|time| time > 0 && time <= i64::MAX as u64)) {
        return Err(PlanningError::invalid("defaults"));
    }
    encode(value)
}

#[derive(Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
struct CategorySaveRequest {
    mutation_id: String,
    title: String,
    color: Option<String>,
    expected_revision: u64,
}

pub(crate) fn category_save(payload: Value) -> Result<Value, PlanningError> {
    let mut request: CategorySaveRequest = decode(payload)?;
    PlanningOperationGetRequest { mutation_id: request.mutation_id.clone() }.validate()?;
    if request.title.trim().is_empty() || request.title.len() > 128
        || request.title.chars().any(char::is_control) {
        return Err(PlanningError::invalid("title"));
    }
    if request.expected_revision >= i64::MAX as u64 {
        return Err(PlanningError::invalid("expected_revision"));
    }
    if let Some(color) = &mut request.color {
        if color.len() != 7 || !color.starts_with('#')
            || !color.as_bytes()[1..].iter().all(u8::is_ascii_hexdigit) {
            return Err(PlanningError::invalid("color"));
        }
        color.make_ascii_uppercase();
    }
    encode(request)
}

pub(crate) fn projection(mut payload: Value) -> Result<Value, PlanningError> {
    let object = payload.as_object_mut().ok_or_else(|| PlanningError::invalid("payload"))?;
    let granularity = object.remove("chart_granularity").unwrap_or(Value::String("day".into()));
    if !matches!(granularity.as_str(), Some("day" | "month")) {
        return Err(PlanningError::invalid("chart_granularity"));
    }
    let request: PlanningFinanceProjectionRequest = decode(payload)?;
    request.validate()?;
    finance_filter(request.filter.clone())?;
    let mut result = encode(request)?;
    result.as_object_mut().expect("serialized request object").insert("chart_granularity".into(), granularity);
    Ok(result)
}

pub(crate) fn categories(mut payload: Value) -> Result<Value, PlanningError> {
    let object = payload.as_object_mut().ok_or_else(|| PlanningError::invalid("payload"))?;
    let cursor = object.remove("cursor").unwrap_or(Value::Null);
    if !cursor.is_null() && !cursor.as_str().is_some_and(|value| !value.is_empty() && value.len() <= 4096 && !value.chars().any(char::is_control)) {
        return Err(PlanningError::invalid("cursor"));
    }
    let request: PlanningFinanceCategoriesRequest = decode(payload)?;
    request.validate()?;
    let mut result = encode(request)?;
    result.as_object_mut().expect("serialized request object").insert("cursor".into(), cursor);
    Ok(result)
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn budget_defaults_preserve_iso_precision_allow_zero_and_require_strict_cas_requests() {
        let request = json!({"mutation_id":"defaults", "currency":"CNY", "monthly_amount":"0", "expected_revision":0});
        assert_eq!(budget_defaults_save(request.clone()).unwrap()["monthly_amount"], "0.00");
        for (currency, amount, canonical) in [("JPY", "2.0000", "2"), ("BHD", "1.001", "1.001"), ("CLF", "0.0001", "0.0001")] {
            let mut value = request.clone();
            value["currency"] = json!(currency);
            value["monthly_amount"] = json!(amount);
            assert_eq!(budget_defaults_save(value).unwrap()["monthly_amount"], canonical);
        }
        for (field, value) in [("currency", json!("XXX")), ("currency", json!("cny")), ("monthly_amount", json!("-0")),
            ("monthly_amount", json!("0.001")), ("monthly_amount", json!("1e2")), ("monthly_amount", json!("1000000000000000000")),
            ("monthly_amount", json!(1)), ("expected_revision", json!(-1)), ("expected_revision", json!(i64::MAX)), ("extra", json!(true))] {
            let mut invalid = request.clone();
            invalid[field] = value;
            assert!(budget_defaults_save(invalid).is_err());
        }
        assert!(budget_defaults_get(json!({"currency":"CNY", "extra":true})).is_err());
        assert!(budget_defaults_get(json!({})).is_err());
        let zero = json!({"currency":"CNY", "monthly_amount":"0.00", "revision":0, "updated_at_unix_ms":null});
        assert_eq!(budget_defaults_value(zero.clone()).unwrap(), zero);
        let mut invalid = zero;
        invalid["monthly_amount"] = json!("1.00");
        assert!(budget_defaults_value(invalid).is_err());
    }

    #[test]
    fn category_requires_bounded_title_hex_and_compare_and_swap_revision() {
        let request = json!({"mutation_id":"category", "title":"Food", "color":"#abcdef", "expected_revision":0});
        assert_eq!(category_save(request.clone()).unwrap()["color"], "#ABCDEF");
        for (field, value) in [("title", json!(" ")), ("color", json!("red")), ("expected_revision", json!(-1)), ("unexpected", json!(true))] {
            let mut invalid = request.clone();
            invalid[field] = value;
            assert!(category_save(invalid).is_err());
        }
    }

    #[test]
    fn projection_extension_defaults_to_days_and_rejects_unknown_granularity() {
        let request = json!({"filter":{"range":{"start_date":"2026-10-01","end_date":"2026-11-01","time_zone":"UTC"}},"records_page":{"limit":10},"budgets_page":{"limit":10}});
        assert_eq!(projection(request.clone()).unwrap()["chart_granularity"], "day");
        let mut monthly = request;
        monthly["chart_granularity"] = json!("month");
        assert_eq!(projection(monthly.clone()).unwrap()["chart_granularity"], "month");
        monthly["chart_granularity"] = json!("year");
        assert!(projection(monthly).is_err());
    }

    #[test]
    fn category_pages_keep_the_original_limit_and_accept_only_bounded_cursors() {
        assert_eq!(categories(json!({"search":null,"limit":100})).unwrap()["cursor"], Value::Null);
        assert_eq!(categories(json!({"search":"Food","limit":100,"cursor":"page"})).unwrap()["cursor"], "page");
        for invalid in [json!({"limit":101}), json!({"limit":0}), json!({"limit":100,"cursor":""}), json!({"limit":100,"cursor":12}), json!({"limit":100,"cursor":"x".repeat(4097)}), json!({"limit":100,"extra":true})] {
            assert!(categories(invalid).is_err());
        }
    }
}
