use serde::{Deserialize, Serialize};

use crate::validation::validate_identifier;
use crate::{
    ContractValidationError, PageRequest, PlanningArchiveFilter, PlanningDateRange, PlanningItem,
    RevisionedWritePrecondition,
};

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[cfg_attr(feature = "typescript", derive(ts_rs::TS))]
#[cfg_attr(feature = "typescript", ts(export))]
#[cfg_attr(not(feature = "typescript"), serde(deny_unknown_fields))]
pub struct PlanningMoney {
    pub currency: String,
    pub amount: String,
}

#[derive(Debug, Clone, Copy, Default, PartialEq, Eq, Serialize, Deserialize)]
#[cfg_attr(feature = "typescript", derive(ts_rs::TS))]
#[cfg_attr(feature = "typescript", ts(export))]
#[serde(rename_all = "snake_case")]
pub enum PlanningFinanceDirection {
    #[default]
    Expense,
    Income,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[cfg_attr(feature = "typescript", derive(ts_rs::TS))]
#[cfg_attr(feature = "typescript", ts(export))]
pub struct PlanningFinanceSettings {
    pub default_currency: String,
    #[cfg_attr(feature = "typescript", ts(type = "number"))]
    pub revision: u64,
    #[cfg_attr(feature = "typescript", ts(type = "number | null"))]
    pub updated_at_unix_ms: Option<u64>,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[cfg_attr(feature = "typescript", derive(ts_rs::TS))]
#[cfg_attr(feature = "typescript", ts(export))]
#[cfg_attr(not(feature = "typescript"), serde(deny_unknown_fields))]
pub struct PlanningFinanceSettingsUpdateRequest {
    pub mutation_id: String,
    #[cfg_attr(feature = "typescript", ts(type = "number"))]
    pub expected_revision: u64,
    pub default_currency: String,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[cfg_attr(feature = "typescript", derive(ts_rs::TS))]
#[cfg_attr(feature = "typescript", ts(export))]
pub struct PlanningFinanceSettingsResult {
    pub settings: PlanningFinanceSettings,
    #[cfg_attr(feature = "typescript", ts(type = "number"))]
    pub change_cursor: u64,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[cfg_attr(feature = "typescript", derive(ts_rs::TS))]
#[cfg_attr(feature = "typescript", ts(export))]
pub struct PlanningFinanceRecord {
    pub record_id: String,
    pub money: PlanningMoney,
    pub manual_conversion: Option<PlanningMoney>,
    pub date: String,
    pub direction: PlanningFinanceDirection,
    pub title: String,
    pub notes: String,
    pub category: Option<String>,
    pub purchase_id: Option<String>,
    #[cfg_attr(feature = "typescript", ts(type = "number | null"))]
    pub archived_at_unix_ms: Option<u64>,
    #[cfg_attr(feature = "typescript", ts(type = "number"))]
    pub created_at_unix_ms: u64,
    #[cfg_attr(feature = "typescript", ts(type = "number"))]
    pub updated_at_unix_ms: u64,
    #[cfg_attr(feature = "typescript", ts(type = "number"))]
    pub revision: u64,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[cfg_attr(feature = "typescript", derive(ts_rs::TS))]
#[cfg_attr(feature = "typescript", ts(export))]
#[cfg_attr(not(feature = "typescript"), serde(deny_unknown_fields))]
pub struct PlanningFinanceRecordCreateRequest {
    pub mutation_id: String,
    pub amount: String,
    #[serde(default)]
    pub currency: Option<String>,
    #[serde(default)]
    pub date: Option<String>,
    pub time_zone: String,
    #[serde(default)]
    pub direction: PlanningFinanceDirection,
    #[serde(default)]
    pub title: String,
    #[serde(default)]
    pub notes: String,
    #[serde(default)]
    pub category: Option<String>,
    #[serde(default)]
    pub manual_conversion: Option<PlanningMoney>,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[cfg_attr(feature = "typescript", derive(ts_rs::TS))]
#[cfg_attr(feature = "typescript", ts(export))]
#[cfg_attr(not(feature = "typescript"), serde(deny_unknown_fields))]
pub struct PlanningFinanceRecordUpdateRequest {
    pub mutation_id: String,
    pub precondition: RevisionedWritePrecondition,
    pub money: PlanningMoney,
    #[serde(deserialize_with = "required_option")]
    pub manual_conversion: Option<PlanningMoney>,
    pub date: String,
    pub direction: PlanningFinanceDirection,
    pub title: String,
    pub notes: String,
    #[serde(deserialize_with = "required_option")]
    pub category: Option<String>,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[cfg_attr(feature = "typescript", derive(ts_rs::TS))]
#[cfg_attr(feature = "typescript", ts(export))]
#[cfg_attr(not(feature = "typescript"), serde(deny_unknown_fields))]
pub struct PlanningFinanceRecordsListRequest {
    pub range: PlanningDateRange,
    pub page: PageRequest,
    #[serde(default)]
    pub archive: PlanningArchiveFilter,
    #[serde(default)]
    pub direction: Option<PlanningFinanceDirection>,
    #[serde(default)]
    pub effective_currency: Option<String>,
    #[serde(default)]
    pub category: Option<String>,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[cfg_attr(feature = "typescript", derive(ts_rs::TS))]
#[cfg_attr(feature = "typescript", ts(export))]
pub struct PlanningFinanceRecordsListResult {
    pub records: Vec<PlanningFinanceRecord>,
    pub next_cursor: Option<String>,
    #[cfg_attr(feature = "typescript", ts(type = "number"))]
    pub change_cursor: u64,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[cfg_attr(feature = "typescript", derive(ts_rs::TS))]
#[cfg_attr(feature = "typescript", ts(export))]
pub struct PlanningBudget {
    pub budget_id: String,
    pub title: String,
    pub period_start_date: String,
    pub period_end_date: String,
    pub limit: PlanningMoney,
    pub category: Option<String>,
    #[cfg_attr(feature = "typescript", ts(type = "number | null"))]
    pub archived_at_unix_ms: Option<u64>,
    #[cfg_attr(feature = "typescript", ts(type = "number"))]
    pub created_at_unix_ms: u64,
    #[cfg_attr(feature = "typescript", ts(type = "number"))]
    pub updated_at_unix_ms: u64,
    #[cfg_attr(feature = "typescript", ts(type = "number"))]
    pub revision: u64,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[cfg_attr(feature = "typescript", derive(ts_rs::TS))]
#[cfg_attr(feature = "typescript", ts(export))]
#[cfg_attr(not(feature = "typescript"), serde(deny_unknown_fields))]
pub struct PlanningBudgetCreateRequest {
    pub mutation_id: String,
    pub title: String,
    pub period_start_date: String,
    pub period_end_date: String,
    pub limit: PlanningMoney,
    #[serde(default)]
    pub category: Option<String>,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[cfg_attr(feature = "typescript", derive(ts_rs::TS))]
#[cfg_attr(feature = "typescript", ts(export))]
#[cfg_attr(not(feature = "typescript"), serde(deny_unknown_fields))]
pub struct PlanningBudgetUpdateRequest {
    pub mutation_id: String,
    pub precondition: RevisionedWritePrecondition,
    pub title: String,
    pub period_start_date: String,
    pub period_end_date: String,
    pub limit: PlanningMoney,
    #[serde(deserialize_with = "required_option")]
    pub category: Option<String>,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[cfg_attr(feature = "typescript", derive(ts_rs::TS))]
#[cfg_attr(feature = "typescript", ts(export))]
pub struct PlanningBudgetStatus {
    pub budget: PlanningBudget,
    pub expense: String,
    pub remaining: String,
    pub exceeded: bool,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[cfg_attr(feature = "typescript", derive(ts_rs::TS))]
#[cfg_attr(feature = "typescript", ts(export))]
#[cfg_attr(not(feature = "typescript"), serde(deny_unknown_fields))]
pub struct PlanningBudgetsListRequest {
    pub range: PlanningDateRange,
    pub page: PageRequest,
    #[serde(default)]
    pub archive: PlanningArchiveFilter,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[cfg_attr(feature = "typescript", derive(ts_rs::TS))]
#[cfg_attr(feature = "typescript", ts(export))]
pub struct PlanningBudgetsListResult {
    pub budgets: Vec<PlanningBudgetStatus>,
    pub next_cursor: Option<String>,
    #[cfg_attr(feature = "typescript", ts(type = "number"))]
    pub change_cursor: u64,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[cfg_attr(feature = "typescript", derive(ts_rs::TS))]
#[cfg_attr(feature = "typescript", ts(export))]
#[serde(tag = "kind", rename_all = "snake_case")]
#[cfg_attr(not(feature = "typescript"), serde(deny_unknown_fields))]
pub enum PlanningPurchaseTaskLink {
    None,
    Existing { task_id: String },
    Dedicated { task_id: String },
}

#[derive(Debug, Clone, Default, PartialEq, Eq, Serialize, Deserialize)]
#[cfg_attr(feature = "typescript", derive(ts_rs::TS))]
#[cfg_attr(feature = "typescript", ts(export))]
#[serde(tag = "kind", rename_all = "snake_case")]
#[cfg_attr(not(feature = "typescript"), serde(deny_unknown_fields))]
pub enum PlanningPurchaseTaskRequest {
    #[default]
    None,
    Existing {
        task_id: String,
    },
    CreateDedicated,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[cfg_attr(feature = "typescript", derive(ts_rs::TS))]
#[cfg_attr(feature = "typescript", ts(export))]
pub struct PlanningPurchasePlan {
    pub purchase_id: String,
    pub title: String,
    pub notes: String,
    pub expected: PlanningMoney,
    pub manual_conversion: Option<PlanningMoney>,
    pub planned_date: Option<String>,
    pub category: Option<String>,
    pub task_link: PlanningPurchaseTaskLink,
    pub settled_record_id: Option<String>,
    #[cfg_attr(feature = "typescript", ts(type = "number | null"))]
    pub archived_at_unix_ms: Option<u64>,
    #[cfg_attr(feature = "typescript", ts(type = "number"))]
    pub created_at_unix_ms: u64,
    #[cfg_attr(feature = "typescript", ts(type = "number"))]
    pub updated_at_unix_ms: u64,
    #[cfg_attr(feature = "typescript", ts(type = "number"))]
    pub revision: u64,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[cfg_attr(feature = "typescript", derive(ts_rs::TS))]
#[cfg_attr(feature = "typescript", ts(export))]
#[cfg_attr(not(feature = "typescript"), serde(deny_unknown_fields))]
pub struct PlanningPurchaseCreateRequest {
    pub mutation_id: String,
    pub title: String,
    #[serde(default)]
    pub notes: String,
    pub expected: PlanningMoney,
    #[serde(default)]
    pub manual_conversion: Option<PlanningMoney>,
    #[serde(default)]
    pub planned_date: Option<String>,
    #[serde(default)]
    pub category: Option<String>,
    #[serde(default)]
    pub task: PlanningPurchaseTaskRequest,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[cfg_attr(feature = "typescript", derive(ts_rs::TS))]
#[cfg_attr(feature = "typescript", ts(export))]
#[cfg_attr(not(feature = "typescript"), serde(deny_unknown_fields))]
pub struct PlanningPurchaseUpdateRequest {
    pub mutation_id: String,
    pub precondition: RevisionedWritePrecondition,
    pub title: String,
    pub notes: String,
    pub expected: PlanningMoney,
    #[serde(deserialize_with = "required_option")]
    pub manual_conversion: Option<PlanningMoney>,
    #[serde(deserialize_with = "required_option")]
    pub planned_date: Option<String>,
    #[serde(deserialize_with = "required_option")]
    pub category: Option<String>,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[cfg_attr(feature = "typescript", derive(ts_rs::TS))]
#[cfg_attr(feature = "typescript", ts(export))]
#[cfg_attr(not(feature = "typescript"), serde(deny_unknown_fields))]
pub struct PlanningPurchaseSettleRequest {
    pub mutation_id: String,
    pub precondition: RevisionedWritePrecondition,
    pub actual: PlanningMoney,
    #[serde(default)]
    pub manual_conversion: Option<PlanningMoney>,
    #[serde(default)]
    pub date: Option<String>,
    pub time_zone: String,
    #[serde(default)]
    pub notes: String,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[cfg_attr(feature = "typescript", derive(ts_rs::TS))]
#[cfg_attr(feature = "typescript", ts(export))]
#[cfg_attr(not(feature = "typescript"), serde(deny_unknown_fields))]
pub struct PlanningPurchasesListRequest {
    #[serde(default)]
    pub range: Option<PlanningDateRange>,
    pub page: PageRequest,
    #[serde(default)]
    pub archive: PlanningArchiveFilter,
    #[serde(default)]
    pub settled: Option<bool>,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[cfg_attr(feature = "typescript", derive(ts_rs::TS))]
#[cfg_attr(feature = "typescript", ts(export))]
pub struct PlanningPurchasesListResult {
    pub purchases: Vec<PlanningPurchasePlan>,
    pub next_cursor: Option<String>,
    #[cfg_attr(feature = "typescript", ts(type = "number"))]
    pub change_cursor: u64,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[cfg_attr(feature = "typescript", derive(ts_rs::TS))]
#[cfg_attr(feature = "typescript", ts(export))]
#[serde(rename_all = "snake_case")]
pub enum PlanningFinanceEntityKind {
    Record,
    Budget,
    Purchase,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[cfg_attr(feature = "typescript", derive(ts_rs::TS))]
#[cfg_attr(feature = "typescript", ts(export))]
#[cfg_attr(not(feature = "typescript"), serde(deny_unknown_fields))]
pub struct PlanningFinanceGetRequest {
    pub kind: PlanningFinanceEntityKind,
    pub entity_id: String,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[cfg_attr(feature = "typescript", derive(ts_rs::TS))]
#[cfg_attr(feature = "typescript", ts(export))]
#[serde(tag = "kind", content = "value", rename_all = "snake_case")]
pub enum PlanningFinanceEntity {
    Record(PlanningFinanceRecord),
    Budget(PlanningBudgetStatus),
    Purchase(PlanningPurchasePlan),
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[cfg_attr(feature = "typescript", derive(ts_rs::TS))]
#[cfg_attr(feature = "typescript", ts(export))]
pub struct PlanningFinanceGetResult {
    pub entity: PlanningFinanceEntity,
    #[cfg_attr(feature = "typescript", ts(type = "number"))]
    pub change_cursor: u64,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[cfg_attr(feature = "typescript", derive(ts_rs::TS))]
#[cfg_attr(feature = "typescript", ts(export))]
#[cfg_attr(not(feature = "typescript"), serde(deny_unknown_fields))]
pub struct PlanningFinanceArchiveRequest {
    pub mutation_id: String,
    pub kind: PlanningFinanceEntityKind,
    pub precondition: RevisionedWritePrecondition,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[cfg_attr(feature = "typescript", derive(ts_rs::TS))]
#[cfg_attr(feature = "typescript", ts(export))]
#[cfg_attr(not(feature = "typescript"), serde(deny_unknown_fields))]
pub struct PlanningFinanceRestoreRequest {
    pub mutation_id: String,
    pub kind: PlanningFinanceEntityKind,
    pub precondition: RevisionedWritePrecondition,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[cfg_attr(feature = "typescript", derive(ts_rs::TS))]
#[cfg_attr(feature = "typescript", ts(export))]
#[cfg_attr(not(feature = "typescript"), serde(deny_unknown_fields))]
pub struct PlanningFinanceStatisticsRequest {
    pub range: PlanningDateRange,
    #[serde(default)]
    pub category: Option<String>,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[cfg_attr(feature = "typescript", derive(ts_rs::TS))]
#[cfg_attr(feature = "typescript", ts(export))]
pub struct PlanningCurrencyTotals {
    pub currency: String,
    pub income: String,
    pub expense: String,
    pub net: String,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[cfg_attr(feature = "typescript", derive(ts_rs::TS))]
#[cfg_attr(feature = "typescript", ts(export))]
pub struct PlanningFinanceDaySummary {
    pub date: String,
    pub totals: Vec<PlanningCurrencyTotals>,
    pub planned: Vec<PlanningMoney>,
    #[cfg_attr(feature = "typescript", ts(type = "number"))]
    pub record_count: u64,
    #[cfg_attr(feature = "typescript", ts(type = "number"))]
    pub unsettled_purchase_count: u64,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[cfg_attr(feature = "typescript", derive(ts_rs::TS))]
#[cfg_attr(feature = "typescript", ts(export))]
pub struct PlanningFinanceStatisticsResult {
    pub range: PlanningDateRange,
    pub totals: Vec<PlanningCurrencyTotals>,
    pub planned: Vec<PlanningMoney>,
    pub days: Vec<PlanningFinanceDaySummary>,
    #[cfg_attr(feature = "typescript", ts(type = "number"))]
    pub change_cursor: u64,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[cfg_attr(feature = "typescript", derive(ts_rs::TS))]
#[cfg_attr(feature = "typescript", ts(export))]
#[serde(rename_all = "snake_case")]
pub enum PlanningFinanceAction {
    SettingsUpdate,
    RecordCreate,
    RecordUpdate,
    BudgetCreate,
    BudgetUpdate,
    PurchaseCreate,
    PurchaseUpdate,
    PurchaseSettle,
    Archive,
    Restore,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[cfg_attr(feature = "typescript", derive(ts_rs::TS))]
#[cfg_attr(feature = "typescript", ts(export))]
#[serde(rename_all = "snake_case")]
pub enum PlanningFinanceTaskEffectKind {
    Created,
    Updated,
    Completed,
    Reopened,
    Archived,
    Restored,
    PreservedModified,
    Unchanged,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[cfg_attr(feature = "typescript", derive(ts_rs::TS))]
#[cfg_attr(feature = "typescript", ts(export))]
pub struct PlanningFinanceTaskEffect {
    pub kind: PlanningFinanceTaskEffectKind,
    pub task: PlanningItem,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[cfg_attr(feature = "typescript", derive(ts_rs::TS))]
#[cfg_attr(feature = "typescript", ts(export))]
pub struct PlanningFinanceOperationReceipt {
    pub mutation_id: String,
    pub action: PlanningFinanceAction,
    pub record: Option<PlanningFinanceRecord>,
    pub budget: Option<PlanningBudget>,
    pub purchase: Option<PlanningPurchasePlan>,
    pub settings: Option<PlanningFinanceSettings>,
    pub task_effect: Option<PlanningFinanceTaskEffect>,
    #[cfg_attr(feature = "typescript", ts(type = "number"))]
    pub committed_at_unix_ms: u64,
    #[cfg_attr(feature = "typescript", ts(type = "number"))]
    pub change_cursor: u64,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[cfg_attr(feature = "typescript", derive(ts_rs::TS))]
#[cfg_attr(feature = "typescript", ts(export))]
pub struct PlanningFinanceMutationResult {
    pub receipt: PlanningFinanceOperationReceipt,
    pub replayed: bool,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[cfg_attr(feature = "typescript", derive(ts_rs::TS))]
#[cfg_attr(feature = "typescript", ts(export))]
pub struct PlanningFinanceOperationGetResult {
    pub receipt: Option<PlanningFinanceOperationReceipt>,
}

impl PlanningMoney {
    pub fn validate(&self) -> Result<(), ContractValidationError> {
        currency(&self.currency)?;
        decimal(&self.amount)
    }
}

impl PlanningFinanceSettingsUpdateRequest {
    pub fn validate(&self) -> Result<(), ContractValidationError> {
        mutation(&self.mutation_id)?;
        currency(&self.default_currency)?;
        if self.expected_revision >= i64::MAX as u64 {
            return Err(invalid("expected_revision", "must be a supported revision"));
        }
        Ok(())
    }
}

impl PlanningFinanceRecordCreateRequest {
    pub fn validate(&self) -> Result<(), ContractValidationError> {
        mutation(&self.mutation_id)?;
        decimal(&self.amount)?;
        if let Some(value) = &self.currency {
            currency(value)?;
        }
        if let Some(value) = &self.date {
            date("date", value)?;
        }
        zone(&self.time_zone)?;
        optional_text(&self.title, &self.notes)?;
        category(self.category.as_deref())?;
        conversion(&self.manual_conversion)
    }
}

impl PlanningFinanceRecordUpdateRequest {
    pub fn validate(&self) -> Result<(), ContractValidationError> {
        mutation(&self.mutation_id)?;
        precondition(&self.precondition, PlanningFinanceEntityKind::Record)?;
        self.money.validate()?;
        conversion(&self.manual_conversion)?;
        date("date", &self.date)?;
        optional_text(&self.title, &self.notes)?;
        category(self.category.as_deref())
    }
}

impl PlanningFinanceRecordsListRequest {
    pub fn validate(&self) -> Result<(), ContractValidationError> {
        self.range.validate()?;
        page(&self.page)?;
        if let Some(value) = &self.effective_currency {
            currency(value)?;
        }
        category(self.category.as_deref())
    }
}

impl PlanningBudgetCreateRequest {
    pub fn validate(&self) -> Result<(), ContractValidationError> {
        mutation(&self.mutation_id)?;
        budget_fields(
            &self.title,
            &self.period_start_date,
            &self.period_end_date,
            &self.limit,
            self.category.as_deref(),
        )
    }
}

impl PlanningBudgetUpdateRequest {
    pub fn validate(&self) -> Result<(), ContractValidationError> {
        mutation(&self.mutation_id)?;
        precondition(&self.precondition, PlanningFinanceEntityKind::Budget)?;
        budget_fields(
            &self.title,
            &self.period_start_date,
            &self.period_end_date,
            &self.limit,
            self.category.as_deref(),
        )
    }
}

impl PlanningBudgetsListRequest {
    pub fn validate(&self) -> Result<(), ContractValidationError> {
        self.range.validate()?;
        page(&self.page)
    }
}

impl PlanningPurchaseCreateRequest {
    pub fn validate(&self) -> Result<(), ContractValidationError> {
        mutation(&self.mutation_id)?;
        purchase_fields(
            &self.title,
            &self.notes,
            &self.expected,
            &self.manual_conversion,
            self.planned_date.as_deref(),
            self.category.as_deref(),
        )?;
        if let PlanningPurchaseTaskRequest::Existing { task_id } = &self.task {
            identifier("task.task_id", task_id)?;
        }
        Ok(())
    }
}

impl PlanningPurchaseUpdateRequest {
    pub fn validate(&self) -> Result<(), ContractValidationError> {
        mutation(&self.mutation_id)?;
        precondition(&self.precondition, PlanningFinanceEntityKind::Purchase)?;
        purchase_fields(
            &self.title,
            &self.notes,
            &self.expected,
            &self.manual_conversion,
            self.planned_date.as_deref(),
            self.category.as_deref(),
        )
    }
}

impl PlanningPurchaseSettleRequest {
    pub fn validate(&self) -> Result<(), ContractValidationError> {
        mutation(&self.mutation_id)?;
        precondition(&self.precondition, PlanningFinanceEntityKind::Purchase)?;
        self.actual.validate()?;
        conversion(&self.manual_conversion)?;
        if let Some(value) = &self.date {
            date("date", value)?;
        }
        zone(&self.time_zone)?;
        optional_text("", &self.notes)
    }
}

impl PlanningPurchasesListRequest {
    pub fn validate(&self) -> Result<(), ContractValidationError> {
        if let Some(value) = &self.range {
            value.validate()?;
        }
        page(&self.page)
    }
}

impl PlanningFinanceGetRequest {
    pub fn validate(&self) -> Result<(), ContractValidationError> {
        identifier("entity_id", &self.entity_id)
    }
}

impl PlanningFinanceArchiveRequest {
    pub fn validate(&self) -> Result<(), ContractValidationError> {
        mutation(&self.mutation_id)?;
        precondition(&self.precondition, self.kind)
    }
}

impl PlanningFinanceRestoreRequest {
    pub fn validate(&self) -> Result<(), ContractValidationError> {
        mutation(&self.mutation_id)?;
        precondition(&self.precondition, self.kind)
    }
}

impl PlanningFinanceStatisticsRequest {
    pub fn validate(&self) -> Result<(), ContractValidationError> {
        self.range.validate()?;
        category(self.category.as_deref())
    }
}

fn invalid(field: &'static str, reason: &'static str) -> ContractValidationError {
    ContractValidationError::new(field, reason)
}
fn required_option<'de, D: serde::Deserializer<'de>, T: Deserialize<'de>>(
    deserializer: D,
) -> Result<Option<T>, D::Error> {
    Option::<T>::deserialize(deserializer)
}
fn identifier(field: &'static str, value: &str) -> Result<(), ContractValidationError> {
    validate_identifier(field, value)?;
    if value.chars().any(char::is_control) {
        return Err(invalid(field, "must not contain control characters"));
    }
    Ok(())
}
fn mutation(value: &str) -> Result<(), ContractValidationError> {
    identifier("mutation_id", value)
}
fn currency(value: &str) -> Result<(), ContractValidationError> {
    if value.len() != 3 || !value.bytes().all(|value| value.is_ascii_uppercase()) {
        return Err(invalid(
            "currency",
            "must be an uppercase ISO currency code",
        ));
    }
    Ok(())
}
fn decimal(value: &str) -> Result<(), ContractValidationError> {
    let (whole, fraction) = value.split_once('.').map_or((value, ""), |value| value);
    if whole.is_empty()
        || whole.len() > 18
        || !whole.bytes().all(|value| value.is_ascii_digit())
        || fraction.len() > 4
        || !fraction.bytes().all(|value| value.is_ascii_digit())
        || (value.contains('.') && fraction.is_empty())
        || !value
            .bytes()
            .any(|value| value.is_ascii_digit() && value != b'0')
    {
        return Err(invalid(
            "amount",
            "must be a positive decimal string; precision is validated for its currency",
        ));
    }
    Ok(())
}
fn conversion(value: &Option<PlanningMoney>) -> Result<(), ContractValidationError> {
    if let Some(value) = value {
        value.validate()?;
    }
    Ok(())
}
fn date(field: &'static str, value: &str) -> Result<(), ContractValidationError> {
    let bytes = value.as_bytes();
    if bytes.len() != 10
        || bytes[4] != b'-'
        || bytes[7] != b'-'
        || bytes
            .iter()
            .enumerate()
            .any(|(index, byte)| index != 4 && index != 7 && !byte.is_ascii_digit())
    {
        return Err(invalid(field, "must use YYYY-MM-DD"));
    }
    Ok(())
}
fn zone(value: &str) -> Result<(), ContractValidationError> {
    if value.is_empty()
        || value.len() > 128
        || !value.is_ascii()
        || value
            .chars()
            .any(|value| value.is_whitespace() || value.is_control())
    {
        return Err(invalid("time_zone", "must name a bounded IANA time zone"));
    }
    Ok(())
}
fn optional_text(title: &str, notes: &str) -> Result<(), ContractValidationError> {
    if title.len() > 1024 || title.chars().any(char::is_control) {
        return Err(invalid("title", "must be bounded text without controls"));
    }
    if notes.len() > 16384 || notes.contains('\0') {
        return Err(invalid("notes", "must be bounded text without NUL"));
    }
    Ok(())
}
fn required_title(value: &str) -> Result<(), ContractValidationError> {
    optional_text(value, "")?;
    if value.trim().is_empty() {
        return Err(invalid("title", "must not be blank"));
    }
    Ok(())
}
fn category(value: Option<&str>) -> Result<(), ContractValidationError> {
    if let Some(value) = value {
        if value.trim().is_empty() || value.len() > 128 || value.chars().any(char::is_control) {
            return Err(invalid(
                "category",
                "must be a bounded nonblank category or null for uncategorized",
            ));
        }
    }
    Ok(())
}
fn page(value: &PageRequest) -> Result<(), ContractValidationError> {
    value.validate()?;
    if value.limit > 100
        || value
            .cursor
            .as_ref()
            .is_some_and(|value| value.len() > 2048)
    {
        return Err(invalid("page", "must contain bounded pagination"));
    }
    Ok(())
}
fn precondition(
    value: &RevisionedWritePrecondition,
    kind: PlanningFinanceEntityKind,
) -> Result<(), ContractValidationError> {
    value.validate()?;
    identifier("precondition.target_id", &value.target_id)?;
    let expected = match kind {
        PlanningFinanceEntityKind::Record => "planning.finance.record",
        PlanningFinanceEntityKind::Budget => "planning.finance.budget",
        PlanningFinanceEntityKind::Purchase => "planning.finance.purchase",
    };
    if value.target_type != expected
        || value.expected_revision == 0
        || value.expected_revision >= i64::MAX as u64
    {
        return Err(invalid(
            "precondition",
            "must identify the corresponding finance entity revision",
        ));
    }
    Ok(())
}
fn budget_fields(
    title: &str,
    start: &str,
    end: &str,
    limit: &PlanningMoney,
    cat: Option<&str>,
) -> Result<(), ContractValidationError> {
    required_title(title)?;
    date("period_start_date", start)?;
    date("period_end_date", end)?;
    if end <= start {
        return Err(invalid(
            "period_end_date",
            "must be later than the exclusive start date",
        ));
    }
    limit.validate()?;
    category(cat)
}
fn purchase_fields(
    title: &str,
    notes: &str,
    expected: &PlanningMoney,
    manual: &Option<PlanningMoney>,
    planned: Option<&str>,
    cat: Option<&str>,
) -> Result<(), ContractValidationError> {
    required_title(title)?;
    optional_text(title, notes)?;
    expected.validate()?;
    conversion(manual)?;
    if let Some(value) = planned {
        date("planned_date", value)?;
    }
    category(cat)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn quick_record_needs_only_amount_and_trusted_runtime_context() {
        let value: PlanningFinanceRecordCreateRequest = serde_json::from_value(serde_json::json!({"mutation_id":"quick", "amount":"12.30", "time_zone":"Asia/Hong_Kong"})).expect("quick request");
        assert!(value.validate().is_ok());
        assert_eq!(value.currency, None);
        assert_eq!(value.date, None);
        assert_eq!(value.manual_conversion, None);
        assert_eq!(value.direction, PlanningFinanceDirection::Expense);
    }

    #[test]
    fn amount_is_a_positive_decimal_fact_not_a_float_or_exponent() {
        for amount in [
            "-1", "0", "0.0000", "1e4", "NaN", "1.", ".3", "1.00001", "1,000",
        ] {
            assert!(
                PlanningMoney {
                    currency: "CNY".into(),
                    amount: amount.into()
                }
                .validate()
                .is_err(),
                "{amount}"
            );
        }
        assert!(
            PlanningMoney {
                currency: "BHD".into(),
                amount: "1.001".into()
            }
            .validate()
            .is_ok()
        );
        assert!(
            serde_json::from_value::<PlanningMoney>(
                serde_json::json!({"currency":"CNY","amount":1.2})
            )
            .is_err()
        );
    }

    #[test]
    fn updates_require_explicit_nullable_fields_and_forbid_model_owner() {
        let value = serde_json::json!({"mutation_id":"edit","precondition":{"target_type":"planning.finance.record","target_id":"r","expected_revision":1},"money":{"currency":"USD","amount":"1"},"date":"2026-10-01","direction":"expense","title":"","notes":"","category":null});
        assert!(serde_json::from_value::<PlanningFinanceRecordUpdateRequest>(value).is_err());
        #[cfg(not(feature = "typescript"))]
        assert!(serde_json::from_value::<PlanningFinanceRecordCreateRequest>(serde_json::json!({"mutation_id":"q","amount":"1","time_zone":"UTC","workspace_id":"someone_else"})).is_err());
    }
}
