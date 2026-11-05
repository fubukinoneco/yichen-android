use std::collections::BTreeMap;

use postgres::Transaction;
use serde::{Deserialize, Serialize};
use uuid::Uuid;
use yichen_contracts::*;

use crate::calendar::resolve_range;
use crate::finance::{
    currency_exponent, effective_money, formatted_amount, manual_conversion, money, record_date,
    scaled_amount, valid_date,
};
use crate::mutation::Mutation;
use crate::store::{
    ITEM_FIELDS, change_cursor, field, hash_json, integrity, positive, read_transaction, row_item,
    signed, storage, write_item_with_recurrence as write_item,
};
use crate::{PlanningError, PlanningErrorKind, PlanningScope, PostgresPlanningService};

#[derive(Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
struct TaskUndo {
    before: PlanningItem,
    expected_revision: u64,
}

#[derive(Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
struct StoredPurchase {
    purchase: PlanningPurchasePlan,
    managed_task_revision: Option<u64>,
    completion_undo: Option<TaskUndo>,
    archive_undo: Option<TaskUndo>,
}

#[derive(Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
struct FinanceCursor {
    version: u8,
    change_cursor: u64,
    query_hash: Vec<u8>,
    date: String,
    entity_id: String,
}

impl PostgresPlanningService {
    pub fn finance_settings_get(
        &self,
        scope: &PlanningScope,
    ) -> Result<PlanningFinanceSettingsResult, PlanningError> {
        let mut client = self.client()?;
        let mut tx = read_transaction(&mut client)?;
        let cursor = change_cursor(&mut tx, scope)?;
        let settings = settings(&mut tx, scope)?;
        tx.commit().map_err(storage)?;
        Ok(PlanningFinanceSettingsResult {
            settings,
            change_cursor: cursor,
        })
    }

    pub fn finance_settings_update(
        &self,
        scope: &PlanningScope,
        now: u64,
        request: PlanningFinanceSettingsUpdateRequest,
    ) -> Result<PlanningFinanceMutationResult, PlanningError> {
        request.validate()?;
        currency_exponent(&request.default_currency)?;
        self.finance_mutate(scope, now, &request.mutation_id, PlanningFinanceAction::SettingsUpdate, &request, |tx, now| {
            let current = settings(tx, scope)?;
            if current.revision != request.expected_revision { return Err(PlanningError::conflict(current.revision)); }
            let updated = PlanningFinanceSettings { default_currency: request.default_currency.clone(), revision: next_revision(current.revision)?, updated_at_unix_ms: Some(now.max(current.updated_at_unix_ms.unwrap_or(now))) };
            let data = json(&updated)?;
            let revision = signed(updated.revision)?;
            tx.execute("INSERT INTO yichen_planning.finance_settings (scope_id,data,revision) VALUES ($1,$2,$3) ON CONFLICT(scope_id) DO UPDATE SET data=$2,revision=$3", &[&scope.workspace_id(),&data,&revision]).map_err(storage)?;
            let mut receipt = blank_receipt(&request.mutation_id, PlanningFinanceAction::SettingsUpdate, now);
            receipt.settings = Some(updated);
            Ok(receipt)
        })
    }

    pub fn finance_record_create(
        &self,
        scope: &PlanningScope,
        now: u64,
        request: PlanningFinanceRecordCreateRequest,
    ) -> Result<PlanningFinanceMutationResult, PlanningError> {
        request.validate()?;
        self.finance_mutate(
            scope,
            now,
            &request.mutation_id,
            PlanningFinanceAction::RecordCreate,
            &request,
            |tx, now| {
                let currency = match &request.currency {
                    Some(currency) => currency.clone(),
                    None => settings(tx, scope)?.default_currency,
                };
                let record = PlanningFinanceRecord {
                    record_id: id("pfr"),
                    money: money(&PlanningMoney {
                        currency,
                        amount: request.amount.clone(),
                    })?,
                    manual_conversion: manual_conversion(&request.manual_conversion)?,
                    date: record_date(now, request.date.as_deref(), &request.time_zone)?,
                    direction: request.direction,
                    title: request.title.trim().into(),
                    notes: request.notes.clone(),
                    category: trimmed_category(&request.category),
                    purchase_id: None,
                    archived_at_unix_ms: None,
                    created_at_unix_ms: now,
                    updated_at_unix_ms: now,
                    revision: 1,
                };
                save_record(tx, scope, &record, None)?;
                let mut receipt = blank_receipt(
                    &request.mutation_id,
                    PlanningFinanceAction::RecordCreate,
                    now,
                );
                receipt.record = Some(record);
                Ok(receipt)
            },
        )
    }

    pub fn finance_record_update(
        &self,
        scope: &PlanningScope,
        now: u64,
        request: PlanningFinanceRecordUpdateRequest,
    ) -> Result<PlanningFinanceMutationResult, PlanningError> {
        request.validate()?;
        self.finance_mutate(
            scope,
            now,
            &request.mutation_id,
            PlanningFinanceAction::RecordUpdate,
            &request,
            |tx, now| {
                let mut record = load_record(tx, scope, &request.precondition.target_id)?;
                check_revision(record.revision, &request.precondition)?;
                active(record.archived_at_unix_ms)?;
                if record.purchase_id.is_some()
                    && request.direction != PlanningFinanceDirection::Expense
                {
                    return Err(PlanningError::new(PlanningErrorKind::StateConflict));
                }
                let previous = record.revision;
                record.money = money(&request.money)?;
                record.manual_conversion = manual_conversion(&request.manual_conversion)?;
                record.date = valid_date("date", &request.date)?;
                record.direction = request.direction;
                record.title = request.title.trim().into();
                record.notes.clone_from(&request.notes);
                record.category = trimmed_category(&request.category);
                record.revision = next_revision(previous)?;
                record.updated_at_unix_ms = now.max(record.updated_at_unix_ms);
                let mut receipt = blank_receipt(
                    &request.mutation_id,
                    PlanningFinanceAction::RecordUpdate,
                    now,
                );
                if let Some(purchase_id) = &record.purchase_id {
                    let mut stored = load_purchase(tx, scope, purchase_id)?;
                    if stored.purchase.settled_record_id.as_deref() != Some(&record.record_id) {
                        return Err(integrity());
                    }
                    let revision = stored.purchase.revision;
                    touch_purchase(&mut stored, now)?;
                    save_purchase(tx, scope, &stored, Some(revision))?;
                    receipt.purchase = Some(stored.purchase);
                }
                save_record(tx, scope, &record, Some(previous))?;
                receipt.record = Some(record);
                Ok(receipt)
            },
        )
    }

    pub fn finance_budget_create(
        &self,
        scope: &PlanningScope,
        now: u64,
        request: PlanningBudgetCreateRequest,
    ) -> Result<PlanningFinanceMutationResult, PlanningError> {
        request.validate()?;
        self.finance_mutate(
            scope,
            now,
            &request.mutation_id,
            PlanningFinanceAction::BudgetCreate,
            &request,
            |tx, now| {
                let budget = PlanningBudget {
                    budget_id: id("pfb"),
                    title: request.title.trim().into(),
                    period_start_date: valid_date("period_start_date", &request.period_start_date)?,
                    period_end_date: valid_date("period_end_date", &request.period_end_date)?,
                    limit: money(&request.limit)?,
                    category: trimmed_category(&request.category),
                    archived_at_unix_ms: None,
                    created_at_unix_ms: now,
                    updated_at_unix_ms: now,
                    revision: 1,
                };
                save_budget(tx, scope, &budget, None)?;
                let mut receipt = blank_receipt(
                    &request.mutation_id,
                    PlanningFinanceAction::BudgetCreate,
                    now,
                );
                receipt.budget = Some(budget);
                Ok(receipt)
            },
        )
    }

    pub fn finance_budget_update(
        &self,
        scope: &PlanningScope,
        now: u64,
        request: PlanningBudgetUpdateRequest,
    ) -> Result<PlanningFinanceMutationResult, PlanningError> {
        request.validate()?;
        self.finance_mutate(
            scope,
            now,
            &request.mutation_id,
            PlanningFinanceAction::BudgetUpdate,
            &request,
            |tx, now| {
                let mut budget = load_budget(tx, scope, &request.precondition.target_id)?;
                check_revision(budget.revision, &request.precondition)?;
                active(budget.archived_at_unix_ms)?;
                let previous = budget.revision;
                budget.title = request.title.trim().into();
                budget.period_start_date =
                    valid_date("period_start_date", &request.period_start_date)?;
                budget.period_end_date = valid_date("period_end_date", &request.period_end_date)?;
                budget.limit = money(&request.limit)?;
                budget.category = trimmed_category(&request.category);
                budget.revision = next_revision(previous)?;
                budget.updated_at_unix_ms = now.max(budget.updated_at_unix_ms);
                save_budget(tx, scope, &budget, Some(previous))?;
                let mut receipt = blank_receipt(
                    &request.mutation_id,
                    PlanningFinanceAction::BudgetUpdate,
                    now,
                );
                receipt.budget = Some(budget);
                Ok(receipt)
            },
        )
    }

    pub fn finance_purchase_create(
        &self,
        scope: &PlanningScope,
        now: u64,
        request: PlanningPurchaseCreateRequest,
    ) -> Result<PlanningFinanceMutationResult, PlanningError> {
        request.validate()?;
        self.finance_mutate(
            scope,
            now,
            &request.mutation_id,
            PlanningFinanceAction::PurchaseCreate,
            &request,
            |tx, now| {
                let planned = request
                    .planned_date
                    .as_deref()
                    .map(|value| valid_date("planned_date", value))
                    .transpose()?;
                let mut receipt = blank_receipt(
                    &request.mutation_id,
                    PlanningFinanceAction::PurchaseCreate,
                    now,
                );
                let (task_link, managed_revision) = match &request.task {
                    PlanningPurchaseTaskRequest::None => (PlanningPurchaseTaskLink::None, None),
                    PlanningPurchaseTaskRequest::Existing { task_id } => {
                        let task = load_task(tx, scope, task_id)?;
                        if task.effectively_archived {
                            return Err(PlanningError::new(PlanningErrorKind::ReferenceArchived));
                        }
                        (
                            PlanningPurchaseTaskLink::Existing {
                                task_id: task.item_id,
                            },
                            None,
                        )
                    }
                    PlanningPurchaseTaskRequest::CreateDedicated => {
                        let task = Mutation::TaskCreate(PlanningTaskCreateRequest {
                            mutation_id: request.mutation_id.clone(),
                            title: request.title.clone(),
                            notes: String::new(),
                            parent_task_id: None,
                            task_date: planned.clone(),
                        })
                        .apply(now, None)?;
                        write_item(tx, scope, &task, None)?;
                        receipt.task_effect = Some(PlanningFinanceTaskEffect {
                            kind: PlanningFinanceTaskEffectKind::Created,
                            task: task.clone(),
                        });
                        (
                            PlanningPurchaseTaskLink::Dedicated {
                                task_id: task.item_id,
                            },
                            Some(task.revision),
                        )
                    }
                };
                let stored = StoredPurchase {
                    purchase: PlanningPurchasePlan {
                        purchase_id: id("pfp"),
                        title: request.title.trim().into(),
                        notes: request.notes.clone(),
                        expected: money(&request.expected)?,
                        manual_conversion: manual_conversion(&request.manual_conversion)?,
                        planned_date: planned,
                        category: trimmed_category(&request.category),
                        task_link,
                        settled_record_id: None,
                        archived_at_unix_ms: None,
                        created_at_unix_ms: now,
                        updated_at_unix_ms: now,
                        revision: 1,
                    },
                    managed_task_revision: managed_revision,
                    completion_undo: None,
                    archive_undo: None,
                };
                save_purchase(tx, scope, &stored, None)?;
                receipt.purchase = Some(stored.purchase);
                Ok(receipt)
            },
        )
    }

    pub fn finance_purchase_update(
        &self,
        scope: &PlanningScope,
        now: u64,
        request: PlanningPurchaseUpdateRequest,
    ) -> Result<PlanningFinanceMutationResult, PlanningError> {
        request.validate()?;
        self.finance_mutate(
            scope,
            now,
            &request.mutation_id,
            PlanningFinanceAction::PurchaseUpdate,
            &request,
            |tx, now| {
                let mut stored = load_purchase(tx, scope, &request.precondition.target_id)?;
                check_revision(stored.purchase.revision, &request.precondition)?;
                active(stored.purchase.archived_at_unix_ms)?;
                let revision = stored.purchase.revision;
                stored.purchase.title = request.title.trim().into();
                stored.purchase.notes.clone_from(&request.notes);
                stored.purchase.expected = money(&request.expected)?;
                stored.purchase.manual_conversion = manual_conversion(&request.manual_conversion)?;
                stored.purchase.planned_date = request
                    .planned_date
                    .as_deref()
                    .map(|value| valid_date("planned_date", value))
                    .transpose()?;
                stored.purchase.category = trimmed_category(&request.category);
                touch_purchase(&mut stored, now)?;
                let mut receipt = blank_receipt(
                    &request.mutation_id,
                    PlanningFinanceAction::PurchaseUpdate,
                    now,
                );
                if stored.purchase.settled_record_id.is_none() {
                    receipt.task_effect = synchronize_purchase_task(tx, scope, &mut stored, now)?;
                }
                save_purchase(tx, scope, &stored, Some(revision))?;
                receipt.purchase = Some(stored.purchase);
                Ok(receipt)
            },
        )
    }

    pub fn finance_purchase_settle(
        &self,
        scope: &PlanningScope,
        now: u64,
        request: PlanningPurchaseSettleRequest,
    ) -> Result<PlanningFinanceMutationResult, PlanningError> {
        request.validate()?;
        self.finance_mutate(
            scope,
            now,
            &request.mutation_id,
            PlanningFinanceAction::PurchaseSettle,
            &request,
            |tx, now| {
                let mut stored = load_purchase(tx, scope, &request.precondition.target_id)?;
                check_revision(stored.purchase.revision, &request.precondition)?;
                active(stored.purchase.archived_at_unix_ms)?;
                if stored.purchase.settled_record_id.is_some() {
                    return Err(PlanningError::new(PlanningErrorKind::StateConflict));
                }
                let record = PlanningFinanceRecord {
                    record_id: id("pfr"),
                    money: money(&request.actual)?,
                    manual_conversion: manual_conversion(&request.manual_conversion)?,
                    date: record_date(now, request.date.as_deref(), &request.time_zone)?,
                    direction: PlanningFinanceDirection::Expense,
                    title: stored.purchase.title.clone(),
                    notes: request.notes.clone(),
                    category: stored.purchase.category.clone(),
                    purchase_id: Some(stored.purchase.purchase_id.clone()),
                    archived_at_unix_ms: None,
                    created_at_unix_ms: now,
                    updated_at_unix_ms: now,
                    revision: 1,
                };
                save_record(tx, scope, &record, None)?;
                let revision = stored.purchase.revision;
                stored.purchase.settled_record_id = Some(record.record_id.clone());
                let mut receipt = blank_receipt(
                    &request.mutation_id,
                    PlanningFinanceAction::PurchaseSettle,
                    now,
                );
                receipt.task_effect = complete_purchase_task(tx, scope, &mut stored, now)?;
                touch_purchase(&mut stored, now)?;
                save_purchase(tx, scope, &stored, Some(revision))?;
                receipt.record = Some(record);
                receipt.purchase = Some(stored.purchase);
                Ok(receipt)
            },
        )
    }

    pub fn finance_archive(
        &self,
        scope: &PlanningScope,
        now: u64,
        request: PlanningFinanceArchiveRequest,
    ) -> Result<PlanningFinanceMutationResult, PlanningError> {
        request.validate()?;
        self.finance_mutate(
            scope,
            now,
            &request.mutation_id,
            PlanningFinanceAction::Archive,
            &request,
            |tx, now| {
                archive_or_restore(
                    tx,
                    scope,
                    now,
                    &request.mutation_id,
                    request.kind,
                    &request.precondition,
                    false,
                )
            },
        )
    }

    pub fn finance_restore(
        &self,
        scope: &PlanningScope,
        now: u64,
        request: PlanningFinanceRestoreRequest,
    ) -> Result<PlanningFinanceMutationResult, PlanningError> {
        request.validate()?;
        self.finance_mutate(
            scope,
            now,
            &request.mutation_id,
            PlanningFinanceAction::Restore,
            &request,
            |tx, now| {
                archive_or_restore(
                    tx,
                    scope,
                    now,
                    &request.mutation_id,
                    request.kind,
                    &request.precondition,
                    true,
                )
            },
        )
    }

    pub fn finance_operation_get(
        &self,
        scope: &PlanningScope,
        request: PlanningOperationGetRequest,
    ) -> Result<PlanningFinanceOperationGetResult, PlanningError> {
        request.validate()?;
        let mut client = self.client()?;
        let mut tx = read_transaction(&mut client)?;
        let row=tx.query_opt("SELECT receipt FROM yichen_planning.operations WHERE scope_id=$1 AND mutation_id=$2",&[&scope.workspace_id(),&request.mutation_id]).map_err(storage)?;
        let receipt = row
            .as_ref()
            .map(
                |row| -> Result<Option<PlanningFinanceOperationReceipt>, PlanningError> {
                    let value: serde_json::Value = field(row, "receipt")?;
                    if value.get("record").is_none() {
                        return Ok(None);
                    }
                    let receipt: PlanningFinanceOperationReceipt =
                        serde_json::from_value(value).map_err(|_| integrity())?;
                    if receipt.mutation_id != request.mutation_id {
                        return Err(integrity());
                    }
                    validate_receipt(&receipt)?;
                    Ok(Some(receipt))
                },
            )
            .transpose()?
            .flatten();
        tx.commit().map_err(storage)?;
        Ok(PlanningFinanceOperationGetResult { receipt })
    }

    pub fn finance_get(
        &self,
        scope: &PlanningScope,
        request: PlanningFinanceGetRequest,
    ) -> Result<PlanningFinanceGetResult, PlanningError> {
        request.validate()?;
        let mut client = self.client()?;
        let mut tx = read_transaction(&mut client)?;
        let cursor = change_cursor(&mut tx, scope)?;
        let entity = match request.kind {
            PlanningFinanceEntityKind::Record => {
                PlanningFinanceEntity::Record(load_record(&mut tx, scope, &request.entity_id)?)
            }
            PlanningFinanceEntityKind::Budget => {
                let budget = load_budget(&mut tx, scope, &request.entity_id)?;
                PlanningFinanceEntity::Budget(budget_status(&mut tx, scope, budget)?)
            }
            PlanningFinanceEntityKind::Purchase => PlanningFinanceEntity::Purchase(
                load_purchase(&mut tx, scope, &request.entity_id)?.purchase,
            ),
        };
        tx.commit().map_err(storage)?;
        Ok(PlanningFinanceGetResult {
            entity,
            change_cursor: cursor,
        })
    }

    pub fn finance_records_list(
        &self,
        scope: &PlanningScope,
        request: PlanningFinanceRecordsListRequest,
    ) -> Result<PlanningFinanceRecordsListResult, PlanningError> {
        request.validate()?;
        resolve_range(&request.range)?;
        if let Some(currency) = &request.effective_currency {
            currency_exponent(currency)?;
        }
        let mut client = self.client()?;
        let mut tx = read_transaction(&mut client)?;
        let change_cursor = change_cursor(&mut tx, scope)?;
        let mut intent = request.clone();
        intent.page.cursor = None;
        let hash = hash_json(&("finance.records", scope.workspace_id(), &intent))?;
        let cursor = read_cursor(&request.page, change_cursor, &hash)?;
        let after_date = cursor.as_ref().map(|value| &value.date);
        let after_id = cursor.as_ref().map(|value| &value.entity_id);
        let archive = archive_filter(request.archive);
        let direction = request.direction.map(|value| match value {
            PlanningFinanceDirection::Expense => "expense",
            PlanningFinanceDirection::Income => "income",
        });
        let limit = i64::from(request.page.limit) + 1;
        let mut rows=tx.query("SELECT data,entry_date,record_id FROM yichen_planning.finance_records WHERE scope_id=$1 AND entry_date >= $2 AND entry_date < $3 AND ($4::boolean IS NULL OR archived=$4) AND ($5::text IS NULL OR direction=$5) AND ($6::text IS NULL OR effective_currency=$6) AND ($7::text IS NULL OR category=$7) AND ($8::text IS NULL OR (entry_date,record_id)>($8,$9::text)) ORDER BY entry_date,record_id LIMIT $10",&[&scope.workspace_id(),&request.range.start_date,&request.range.end_date,&archive,&direction,&request.effective_currency,&request.category,&after_date,&after_id,&limit]).map_err(storage)?;
        let next_cursor = finish_page(
            &mut rows,
            request.page.limit,
            change_cursor,
            hash,
            "entry_date",
            "record_id",
        )?;
        let records = rows
            .iter()
            .map(|row| {
                let record: PlanningFinanceRecord =
                    serde_json::from_value(field(row, "data")?).map_err(|_| integrity())?;
                validate_record(&record)?;
                Ok(record)
            })
            .collect::<Result<Vec<_>, PlanningError>>()?;
        tx.commit().map_err(storage)?;
        Ok(PlanningFinanceRecordsListResult {
            records,
            next_cursor,
            change_cursor,
        })
    }

    pub fn finance_budgets_list(
        &self,
        scope: &PlanningScope,
        request: PlanningBudgetsListRequest,
    ) -> Result<PlanningBudgetsListResult, PlanningError> {
        request.validate()?;
        resolve_range(&request.range)?;
        let mut client = self.client()?;
        let mut tx = read_transaction(&mut client)?;
        let change_cursor = change_cursor(&mut tx, scope)?;
        let mut intent = request.clone();
        intent.page.cursor = None;
        let hash = hash_json(&("finance.budgets", scope.workspace_id(), &intent))?;
        let cursor = read_cursor(&request.page, change_cursor, &hash)?;
        let after_date = cursor.as_ref().map(|value| &value.date);
        let after_id = cursor.as_ref().map(|value| &value.entity_id);
        let archive = archive_filter(request.archive);
        let limit = i64::from(request.page.limit) + 1;
        let mut rows=tx.query("SELECT b.data,b.period_start_date,b.budget_id,(SELECT COALESCE(SUM(r.effective_amount),0)::text FROM yichen_planning.finance_records r WHERE r.scope_id=b.scope_id AND NOT r.archived AND r.direction='expense' AND r.entry_date >= b.period_start_date AND r.entry_date < b.period_end_date AND r.effective_currency=b.currency AND (b.category IS NULL OR r.category=b.category)) AS expense FROM yichen_planning.finance_budgets b WHERE b.scope_id=$1 AND b.period_start_date < $3 AND b.period_end_date > $2 AND ($4::boolean IS NULL OR b.archived=$4) AND ($5::text IS NULL OR (b.period_start_date,b.budget_id)>($5,$6::text)) ORDER BY b.period_start_date,b.budget_id LIMIT $7",&[&scope.workspace_id(),&request.range.start_date,&request.range.end_date,&archive,&after_date,&after_id,&limit]).map_err(storage)?;
        let next_cursor = finish_page(
            &mut rows,
            request.page.limit,
            change_cursor,
            hash,
            "period_start_date",
            "budget_id",
        )?;
        let mut budgets = Vec::with_capacity(rows.len());
        for row in &rows {
            let budget: PlanningBudget =
                serde_json::from_value(field(row, "data")?).map_err(|_| integrity())?;
            validate_budget(&budget)?;
            budgets.push(budget_status_from_expense(
                budget,
                &field::<String>(row, "expense")?,
            )?);
        }
        tx.commit().map_err(storage)?;
        Ok(PlanningBudgetsListResult {
            budgets,
            next_cursor,
            change_cursor,
        })
    }

    pub fn finance_purchases_list(
        &self,
        scope: &PlanningScope,
        request: PlanningPurchasesListRequest,
    ) -> Result<PlanningPurchasesListResult, PlanningError> {
        request.validate()?;
        if let Some(range) = &request.range {
            resolve_range(range)?;
        }
        let mut client = self.client()?;
        let mut tx = read_transaction(&mut client)?;
        let change_cursor = change_cursor(&mut tx, scope)?;
        let mut intent = request.clone();
        intent.page.cursor = None;
        let hash = hash_json(&("finance.purchases", scope.workspace_id(), &intent))?;
        let cursor = read_cursor(&request.page, change_cursor, &hash)?;
        let after_date = cursor.as_ref().map(|value| &value.date);
        let after_id = cursor.as_ref().map(|value| &value.entity_id);
        let archive = archive_filter(request.archive);
        let start = request.range.as_ref().map(|range| &range.start_date);
        let end = request.range.as_ref().map(|range| &range.end_date);
        let limit = i64::from(request.page.limit) + 1;
        let mut rows=tx.query("SELECT data,COALESCE(planned_date,'9999-12-31') AS sort_date,purchase_id FROM yichen_planning.finance_purchases WHERE scope_id=$1 AND ($2::text IS NULL OR (planned_date >= $2 AND planned_date < $3)) AND ($4::boolean IS NULL OR archived=$4) AND ($5::boolean IS NULL OR (settled_record_id IS NOT NULL)=$5) AND ($6::text IS NULL OR (COALESCE(planned_date,'9999-12-31'),purchase_id)>($6,$7::text)) ORDER BY COALESCE(planned_date,'9999-12-31'),purchase_id LIMIT $8",&[&scope.workspace_id(),&start,&end,&archive,&request.settled,&after_date,&after_id,&limit]).map_err(storage)?;
        let next_cursor = finish_page(
            &mut rows,
            request.page.limit,
            change_cursor,
            hash,
            "sort_date",
            "purchase_id",
        )?;
        let purchases = rows
            .iter()
            .map(|row| {
                let stored: StoredPurchase =
                    serde_json::from_value(field(row, "data")?).map_err(|_| integrity())?;
                validate_purchase(&stored.purchase)?;
                Ok(stored.purchase)
            })
            .collect::<Result<Vec<_>, PlanningError>>()?;
        tx.commit().map_err(storage)?;
        Ok(PlanningPurchasesListResult {
            purchases,
            next_cursor,
            change_cursor,
        })
    }

    pub fn finance_statistics(
        &self,
        scope: &PlanningScope,
        request: PlanningFinanceStatisticsRequest,
    ) -> Result<PlanningFinanceStatisticsResult, PlanningError> {
        request.validate()?;
        resolve_range(&request.range)?;
        let mut client = self.client()?;
        let mut tx = read_transaction(&mut client)?;
        let change_cursor = change_cursor(&mut tx, scope)?;
        let rows=tx.query("SELECT entry_date,effective_currency,COALESCE(SUM(effective_amount) FILTER(WHERE direction='income'),0)::text AS income,COALESCE(SUM(effective_amount) FILTER(WHERE direction='expense'),0)::text AS expense,COUNT(*)::bigint AS count FROM yichen_planning.finance_records WHERE scope_id=$1 AND NOT archived AND entry_date >= $2 AND entry_date < $3 AND ($4::text IS NULL OR category=$4) GROUP BY entry_date,effective_currency ORDER BY entry_date,effective_currency",&[&scope.workspace_id(),&request.range.start_date,&request.range.end_date,&request.category]).map_err(storage)?;
        let planned_rows=tx.query("SELECT planned_date,effective_currency,SUM(effective_amount)::text AS amount,COUNT(*)::bigint AS count FROM yichen_planning.finance_purchases WHERE scope_id=$1 AND NOT archived AND settled_record_id IS NULL AND planned_date >= $2 AND planned_date < $3 AND ($4::text IS NULL OR category=$4) GROUP BY planned_date,effective_currency ORDER BY planned_date,effective_currency",&[&scope.workspace_id(),&request.range.start_date,&request.range.end_date,&request.category]).map_err(storage)?;
        let mut days = BTreeMap::<String, PlanningFinanceDaySummary>::new();
        let mut totals = BTreeMap::<String, (i128, i128)>::new();
        let mut planned = BTreeMap::<String, i128>::new();
        for row in rows {
            let date: String = field(&row, "entry_date")?;
            let currency: String = field(&row, "effective_currency")?;
            let exponent = currency_exponent(&currency).map_err(|_| integrity())?;
            let income = scaled_amount(&field::<String>(&row, "income")?, exponent, false)
                .map_err(|_| integrity())?;
            let expense = scaled_amount(&field::<String>(&row, "expense")?, exponent, false)
                .map_err(|_| integrity())?;
            let day = days.entry(date.clone()).or_insert_with(|| empty_day(date));
            day.record_count = day
                .record_count
                .checked_add(u64::try_from(field::<i64>(&row, "count")?).map_err(|_| integrity())?)
                .ok_or_else(integrity)?;
            day.totals
                .push(currency_totals(&currency, income, expense)?);
            let total = totals.entry(currency).or_default();
            total.0 = total.0.checked_add(income).ok_or_else(integrity)?;
            total.1 = total.1.checked_add(expense).ok_or_else(integrity)?;
        }
        for row in planned_rows {
            let date: String = field(&row, "planned_date")?;
            let currency: String = field(&row, "effective_currency")?;
            let exponent = currency_exponent(&currency).map_err(|_| integrity())?;
            let amount = scaled_amount(&field::<String>(&row, "amount")?, exponent, false)
                .map_err(|_| integrity())?;
            let day = days.entry(date.clone()).or_insert_with(|| empty_day(date));
            day.unsettled_purchase_count = day
                .unsettled_purchase_count
                .checked_add(u64::try_from(field::<i64>(&row, "count")?).map_err(|_| integrity())?)
                .ok_or_else(integrity)?;
            day.planned.push(PlanningMoney {
                currency: currency.clone(),
                amount: formatted_amount(amount, exponent),
            });
            let total = planned.entry(currency).or_default();
            *total = total.checked_add(amount).ok_or_else(integrity)?;
        }
        let totals = totals
            .into_iter()
            .map(|(currency, (income, expense))| currency_totals(&currency, income, expense))
            .collect::<Result<Vec<_>, _>>()?;
        let planned = planned
            .into_iter()
            .map(|(currency, amount)| {
                Ok(PlanningMoney {
                    amount: formatted_amount(
                        amount,
                        currency_exponent(&currency).map_err(|_| integrity())?,
                    ),
                    currency,
                })
            })
            .collect::<Result<Vec<_>, PlanningError>>()?;
        tx.commit().map_err(storage)?;
        Ok(PlanningFinanceStatisticsResult {
            range: request.range,
            totals,
            planned,
            days: days.into_values().collect(),
            change_cursor,
        })
    }

    fn finance_mutate<R: Serialize>(
        &self,
        scope: &PlanningScope,
        now: u64,
        mutation_id: &str,
        action: PlanningFinanceAction,
        request: &R,
        apply: impl FnOnce(
            &mut Transaction<'_>,
            u64,
        ) -> Result<PlanningFinanceOperationReceipt, PlanningError>,
    ) -> Result<PlanningFinanceMutationResult, PlanningError> {
        if now == 0 || now > i64::MAX as u64 {
            return Err(PlanningError::invalid("now_unix_ms"));
        }
        let request_hash = hash_json(&("planning.finance", action, request))?;
        let mut client = self.client()?;
        let mut tx = client.transaction().map_err(storage)?;
        tx.execute("INSERT INTO yichen_planning.scope_state(scope_id,change_cursor) VALUES($1,0) ON CONFLICT DO NOTHING",&[&scope.workspace_id()]).map_err(storage)?;
        let row=tx.query_one("SELECT change_cursor FROM yichen_planning.scope_state WHERE scope_id=$1 FOR UPDATE",&[&scope.workspace_id()]).map_err(storage)?;
        let cursor: i64 = field(&row, "change_cursor")?;
        if let Some(row)=tx.query_opt("SELECT request_hash,receipt FROM yichen_planning.operations WHERE scope_id=$1 AND mutation_id=$2",&[&scope.workspace_id(),&mutation_id]).map_err(storage)? {
            if field::<Vec<u8>>(&row,"request_hash")? != request_hash { return Err(PlanningError::new(PlanningErrorKind::MutationConflict)); }
            let receipt:PlanningFinanceOperationReceipt=serde_json::from_value(field(&row,"receipt")?).map_err(|_|integrity())?;
            if receipt.mutation_id != mutation_id || receipt.action != action { return Err(integrity()); }
            validate_receipt(&receipt)?;
            tx.commit().map_err(storage)?;
            return Ok(PlanningFinanceMutationResult {receipt,replayed:true});
        }
        let mut receipt = apply(&mut tx, now)?;
        let next = cursor
            .checked_add(1)
            .filter(|value| *value > 0)
            .ok_or_else(integrity)?;
        receipt.change_cursor = positive(next)?;
        validate_receipt(&receipt)?;
        tx.execute(
            "UPDATE yichen_planning.scope_state SET change_cursor=$2 WHERE scope_id=$1",
            &[&scope.workspace_id(), &next],
        )
        .map_err(storage)?;
        tx.execute("INSERT INTO yichen_planning.operations(scope_id,mutation_id,request_hash,receipt) VALUES($1,$2,$3,$4)",&[&scope.workspace_id(),&mutation_id,&request_hash,&json(&receipt)?]).map_err(storage)?;
        tx.commit()
            .map_err(|_| PlanningError::new(PlanningErrorKind::EffectUncertain))?;
        Ok(PlanningFinanceMutationResult {
            receipt,
            replayed: false,
        })
    }
}

fn blank_receipt(
    mutation_id: &str,
    action: PlanningFinanceAction,
    now: u64,
) -> PlanningFinanceOperationReceipt {
    PlanningFinanceOperationReceipt {
        mutation_id: mutation_id.into(),
        action,
        record: None,
        budget: None,
        purchase: None,
        settings: None,
        task_effect: None,
        committed_at_unix_ms: now,
        change_cursor: 0,
    }
}
fn id(prefix: &str) -> String {
    format!("{prefix}_{}", Uuid::new_v4().simple())
}
fn json(value: &impl Serialize) -> Result<serde_json::Value, PlanningError> {
    serde_json::to_value(value).map_err(|_| integrity())
}
fn next_revision(value: u64) -> Result<u64, PlanningError> {
    value
        .checked_add(1)
        .filter(|value| *value <= i64::MAX as u64)
        .ok_or_else(integrity)
}
fn check_revision(
    current: u64,
    precondition: &RevisionedWritePrecondition,
) -> Result<(), PlanningError> {
    if current != precondition.expected_revision {
        Err(PlanningError::conflict(current))
    } else {
        Ok(())
    }
}
fn active(archived: Option<u64>) -> Result<(), PlanningError> {
    if archived.is_some() {
        Err(PlanningError::new(PlanningErrorKind::ItemArchived))
    } else {
        Ok(())
    }
}
fn trimmed_category(value: &Option<String>) -> Option<String> {
    value.as_ref().map(|value| value.trim().to_string())
}
fn settings(
    tx: &mut Transaction<'_>,
    scope: &PlanningScope,
) -> Result<PlanningFinanceSettings, PlanningError> {
    tx.query_opt(
        "SELECT data FROM yichen_planning.finance_settings WHERE scope_id=$1",
        &[&scope.workspace_id()],
    )
    .map_err(storage)?
    .as_ref()
    .map(|row| serde_json::from_value(field(row, "data")?).map_err(|_| integrity()))
    .transpose()
    .map(|value| {
        value.unwrap_or(PlanningFinanceSettings {
            default_currency: "CNY".into(),
            revision: 0,
            updated_at_unix_ms: None,
        })
    })
}
fn load_record(
    tx: &mut Transaction<'_>,
    scope: &PlanningScope,
    record_id: &str,
) -> Result<PlanningFinanceRecord, PlanningError> {
    let row = tx
        .query_opt(
            "SELECT data FROM yichen_planning.finance_records WHERE scope_id=$1 AND record_id=$2",
            &[&scope.workspace_id(), &record_id],
        )
        .map_err(storage)?
        .ok_or_else(|| PlanningError::new(PlanningErrorKind::NotFound))?;
    let value: PlanningFinanceRecord =
        serde_json::from_value(field(&row, "data")?).map_err(|_| integrity())?;
    validate_record(&value)?;
    if value.record_id != record_id {
        return Err(integrity());
    }
    Ok(value)
}
fn load_budget(
    tx: &mut Transaction<'_>,
    scope: &PlanningScope,
    budget_id: &str,
) -> Result<PlanningBudget, PlanningError> {
    let row = tx
        .query_opt(
            "SELECT data FROM yichen_planning.finance_budgets WHERE scope_id=$1 AND budget_id=$2",
            &[&scope.workspace_id(), &budget_id],
        )
        .map_err(storage)?
        .ok_or_else(|| PlanningError::new(PlanningErrorKind::NotFound))?;
    let value: PlanningBudget =
        serde_json::from_value(field(&row, "data")?).map_err(|_| integrity())?;
    validate_budget(&value)?;
    if value.budget_id != budget_id {
        return Err(integrity());
    }
    Ok(value)
}
fn load_purchase(
    tx: &mut Transaction<'_>,
    scope: &PlanningScope,
    purchase_id: &str,
) -> Result<StoredPurchase, PlanningError> {
    let row=tx.query_opt("SELECT data FROM yichen_planning.finance_purchases WHERE scope_id=$1 AND purchase_id=$2",&[&scope.workspace_id(),&purchase_id]).map_err(storage)?.ok_or_else(||PlanningError::new(PlanningErrorKind::NotFound))?;
    let value: StoredPurchase =
        serde_json::from_value(field(&row, "data")?).map_err(|_| integrity())?;
    validate_purchase(&value.purchase)?;
    if value.purchase.purchase_id != purchase_id {
        return Err(integrity());
    }
    Ok(value)
}
fn load_task(
    tx: &mut Transaction<'_>,
    scope: &PlanningScope,
    task_id: &str,
) -> Result<PlanningItem, PlanningError> {
    let row = tx
        .query_opt(
            &format!(
                "SELECT {ITEM_FIELDS} FROM yichen_planning.items WHERE scope_id=$1 AND item_id=$2"
            ),
            &[&scope.workspace_id(), &task_id],
        )
        .map_err(storage)?
        .ok_or_else(|| PlanningError::new(PlanningErrorKind::ReferenceNotFound))?;
    let mut task = row_item(&row)?;
    if task.kind != PlanningItemKind::Task {
        return Err(PlanningError::new(PlanningErrorKind::ItemKindMismatch));
    }
    crate::task_tree::set_task_flags(tx, scope, &mut task)?;
    Ok(task)
}
fn touch_purchase(stored: &mut StoredPurchase, now: u64) -> Result<(), PlanningError> {
    stored.purchase.revision = next_revision(stored.purchase.revision)?;
    stored.purchase.updated_at_unix_ms = now.max(stored.purchase.updated_at_unix_ms);
    Ok(())
}
fn save_record(
    tx: &mut Transaction<'_>,
    scope: &PlanningScope,
    record: &PlanningFinanceRecord,
    previous: Option<u64>,
) -> Result<(), PlanningError> {
    validate_record(record)?;
    let data = json(record)?;
    let effective = effective_money(&record.money, &record.manual_conversion);
    let direction = match record.direction {
        PlanningFinanceDirection::Expense => "expense",
        PlanningFinanceDirection::Income => "income",
    };
    let archived = record.archived_at_unix_ms.is_some();
    let revision = signed(record.revision)?;
    let previous = previous.map(signed).transpose()?;
    let count=if let Some(previous)=previous {
        tx.execute("UPDATE yichen_planning.finance_records SET data=$3,entry_date=$4,direction=$5,category=$6,effective_currency=$7,effective_amount=CAST($8::text AS numeric),purchase_id=$9,archived=$10,revision=$11 WHERE scope_id=$1 AND record_id=$2 AND revision=$12",&[&scope.workspace_id(),&record.record_id,&data,&record.date,&direction,&record.category,&effective.currency,&effective.amount,&record.purchase_id,&archived,&revision,&previous])
    }else{
        tx.execute("INSERT INTO yichen_planning.finance_records(scope_id,record_id,data,entry_date,direction,category,effective_currency,effective_amount,purchase_id,archived,revision) VALUES($1,$2,$3,$4,$5,$6,$7,CAST($8::text AS numeric),$9,$10,$11)",&[&scope.workspace_id(),&record.record_id,&data,&record.date,&direction,&record.category,&effective.currency,&effective.amount,&record.purchase_id,&archived,&revision])
    }.map_err(storage)?;
    if count != 1 {
        return Err(integrity());
    }
    Ok(())
}
fn save_budget(
    tx: &mut Transaction<'_>,
    scope: &PlanningScope,
    budget: &PlanningBudget,
    previous: Option<u64>,
) -> Result<(), PlanningError> {
    validate_budget(budget)?;
    let data = json(budget)?;
    let archived = budget.archived_at_unix_ms.is_some();
    let revision = signed(budget.revision)?;
    let count=if let Some(previous)=previous {
        tx.execute("UPDATE yichen_planning.finance_budgets SET data=$3,period_start_date=$4,period_end_date=$5,category=$6,currency=$7,archived=$8,revision=$9 WHERE scope_id=$1 AND budget_id=$2 AND revision=$10",&[&scope.workspace_id(),&budget.budget_id,&data,&budget.period_start_date,&budget.period_end_date,&budget.category,&budget.limit.currency,&archived,&revision,&signed(previous)?])
    }else{
        tx.execute("INSERT INTO yichen_planning.finance_budgets(scope_id,budget_id,data,period_start_date,period_end_date,category,currency,archived,revision) VALUES($1,$2,$3,$4,$5,$6,$7,$8,$9)",&[&scope.workspace_id(),&budget.budget_id,&data,&budget.period_start_date,&budget.period_end_date,&budget.category,&budget.limit.currency,&archived,&revision])
    }.map_err(storage)?;
    if count != 1 {
        return Err(integrity());
    }
    Ok(())
}
fn save_purchase(
    tx: &mut Transaction<'_>,
    scope: &PlanningScope,
    stored: &StoredPurchase,
    previous: Option<u64>,
) -> Result<(), PlanningError> {
    validate_purchase(&stored.purchase)?;
    let purchase = &stored.purchase;
    let data = json(stored)?;
    let effective = effective_money(&purchase.expected, &purchase.manual_conversion);
    let archived = purchase.archived_at_unix_ms.is_some();
    let revision = signed(purchase.revision)?;
    let count=if let Some(previous)=previous {
        tx.execute("UPDATE yichen_planning.finance_purchases SET data=$3,planned_date=$4,category=$5,effective_currency=$6,effective_amount=CAST($7::text AS numeric),settled_record_id=$8,archived=$9,revision=$10 WHERE scope_id=$1 AND purchase_id=$2 AND revision=$11",&[&scope.workspace_id(),&purchase.purchase_id,&data,&purchase.planned_date,&purchase.category,&effective.currency,&effective.amount,&purchase.settled_record_id,&archived,&revision,&signed(previous)?])
    }else{
        tx.execute("INSERT INTO yichen_planning.finance_purchases(scope_id,purchase_id,data,planned_date,category,effective_currency,effective_amount,settled_record_id,archived,revision) VALUES($1,$2,$3,$4,$5,$6,CAST($7::text AS numeric),$8,$9,$10)",&[&scope.workspace_id(),&purchase.purchase_id,&data,&purchase.planned_date,&purchase.category,&effective.currency,&effective.amount,&purchase.settled_record_id,&archived,&revision])
    }.map_err(storage)?;
    if count != 1 {
        return Err(integrity());
    }
    Ok(())
}

fn task_precondition(task: &PlanningItem) -> RevisionedWritePrecondition {
    RevisionedWritePrecondition {
        target_type: "planning.item".into(),
        target_id: task.item_id.clone(),
        expected_revision: task.revision,
    }
}
fn preserved_task(task: PlanningItem) -> PlanningFinanceTaskEffect {
    PlanningFinanceTaskEffect {
        kind: PlanningFinanceTaskEffectKind::PreservedModified,
        task,
    }
}
fn synchronize_purchase_task(
    tx: &mut Transaction<'_>,
    scope: &PlanningScope,
    stored: &mut StoredPurchase,
    now: u64,
) -> Result<Option<PlanningFinanceTaskEffect>, PlanningError> {
    let PlanningPurchaseTaskLink::Dedicated { task_id } = &stored.purchase.task_link else {
        return Ok(None);
    };
    let current = load_task(tx, scope, task_id)?;
    if current.effectively_archived || current.task_has_children || current.parent_task_id.is_some()
        || current.task_status == Some(PlanningTaskStatus::Completed)
        || stored.managed_task_revision != Some(current.revision)
    {
        return Ok(Some(preserved_task(current)));
    }
    if current.title == stored.purchase.title
        && current.task_date == stored.purchase.planned_date
    {
        return Ok(None);
    }
    let updated = Mutation::TaskUpdate(PlanningTaskUpdateRequest {
        mutation_id: "finance-owned".into(),
        precondition: task_precondition(&current),
        title: stored.purchase.title.clone(),
        notes: current.notes.clone(),
        parent_task_id: current.parent_task_id.clone(),
        task_date: stored.purchase.planned_date.clone(),
    })
    .apply(now, Some(&current))?;
    write_item(tx, scope, &updated, Some(&current))?;
    stored.managed_task_revision = Some(updated.revision);
    Ok(Some(PlanningFinanceTaskEffect {
        kind: PlanningFinanceTaskEffectKind::Updated,
        task: updated,
    }))
}
fn complete_purchase_task(
    tx: &mut Transaction<'_>,
    scope: &PlanningScope,
    stored: &mut StoredPurchase,
    now: u64,
) -> Result<Option<PlanningFinanceTaskEffect>, PlanningError> {
    let PlanningPurchaseTaskLink::Dedicated { task_id } = &stored.purchase.task_link else {
        return Ok(None);
    };
    let current = load_task(tx, scope, task_id)?;
    if current.effectively_archived || current.task_has_children || current.parent_task_id.is_some()
    {
        return Ok(Some(preserved_task(current)));
    }
    if current.task_status == Some(PlanningTaskStatus::Completed) {
        return Ok(Some(PlanningFinanceTaskEffect {
            kind: PlanningFinanceTaskEffectKind::Unchanged,
            task: current,
        }));
    }
    let updated = Mutation::TaskComplete(PlanningTaskCompleteRequest {
        mutation_id: "finance-owned".into(),
        precondition: task_precondition(&current),
        completed: true,
    })
    .apply(now, Some(&current))?;
    write_item(tx, scope, &updated, Some(&current))?;
    stored.completion_undo = Some(TaskUndo {
        before: current,
        expected_revision: updated.revision,
    });
    stored.managed_task_revision = Some(updated.revision);
    Ok(Some(PlanningFinanceTaskEffect {
        kind: PlanningFinanceTaskEffectKind::Completed,
        task: updated,
    }))
}
fn undo_owned_task(
    tx: &mut Transaction<'_>,
    scope: &PlanningScope,
    stored: &mut StoredPurchase,
    now: u64,
    completion: bool,
) -> Result<Option<PlanningFinanceTaskEffect>, PlanningError> {
    let undo = if completion {
        stored.completion_undo.take()
    } else {
        stored.archive_undo.take()
    };
    let Some(undo) = undo else { return Ok(None) };
    let current = load_task(tx, scope, &undo.before.item_id)?;
    if current.revision != undo.expected_revision || current.task_has_children || current.parent_task_id.is_some()
    {
        stored.managed_task_revision = None;
        return Ok(Some(preserved_task(current)));
    }
    let mut restored = undo.before;
    restored.revision = next_revision(current.revision)?;
    restored.updated_at_unix_ms = now.max(current.updated_at_unix_ms);
    write_item(tx, scope, &restored, Some(&current))?;
    stored.managed_task_revision = Some(restored.revision);
    Ok(Some(PlanningFinanceTaskEffect {
        kind: if completion {
            PlanningFinanceTaskEffectKind::Reopened
        } else {
            PlanningFinanceTaskEffectKind::Restored
        },
        task: restored,
    }))
}
fn archive_owned_task(
    tx: &mut Transaction<'_>,
    scope: &PlanningScope,
    stored: &mut StoredPurchase,
    now: u64,
) -> Result<Option<PlanningFinanceTaskEffect>, PlanningError> {
    let PlanningPurchaseTaskLink::Dedicated { task_id } = &stored.purchase.task_link else {
        return Ok(None);
    };
    let current = load_task(tx, scope, task_id)?;
    if current.effectively_archived || current.task_has_children || current.parent_task_id.is_some()
        || current.task_status == Some(PlanningTaskStatus::Completed)
    {
        return Ok(None);
    }
    if stored.managed_task_revision != Some(current.revision)
    {
        return Ok(Some(preserved_task(current)));
    }
    let updated = Mutation::ItemArchive(PlanningArchiveRequest {
        mutation_id: "finance-owned".into(),
        precondition: task_precondition(&current),
    })
    .apply(now, Some(&current))?;
    write_item(tx, scope, &updated, Some(&current))?;
    stored.archive_undo = Some(TaskUndo {
        before: current,
        expected_revision: updated.revision,
    });
    stored.managed_task_revision = Some(updated.revision);
    Ok(Some(PlanningFinanceTaskEffect {
        kind: PlanningFinanceTaskEffectKind::Archived,
        task: updated,
    }))
}
fn archive_state(current: Option<u64>, restore: bool) -> Result<(), PlanningError> {
    if restore && current.is_none() {
        return Err(PlanningError::new(PlanningErrorKind::ItemNotArchived));
    }
    if !restore && current.is_some() {
        return Err(PlanningError::new(PlanningErrorKind::ItemArchived));
    }
    Ok(())
}
fn archive_or_restore(
    tx: &mut Transaction<'_>,
    scope: &PlanningScope,
    now: u64,
    mutation_id: &str,
    kind: PlanningFinanceEntityKind,
    precondition: &RevisionedWritePrecondition,
    restore: bool,
) -> Result<PlanningFinanceOperationReceipt, PlanningError> {
    let mut receipt = blank_receipt(
        mutation_id,
        if restore {
            PlanningFinanceAction::Restore
        } else {
            PlanningFinanceAction::Archive
        },
        now,
    );
    match kind {
        PlanningFinanceEntityKind::Record => {
            let mut record = load_record(tx, scope, &precondition.target_id)?;
            check_revision(record.revision, precondition)?;
            archive_state(record.archived_at_unix_ms, restore)?;
            let previous = record.revision;
            record.revision = next_revision(previous)?;
            record.updated_at_unix_ms = now.max(record.updated_at_unix_ms);
            record.archived_at_unix_ms = if restore {
                None
            } else {
                Some(record.updated_at_unix_ms)
            };
            if let Some(purchase_id) = &record.purchase_id {
                let mut stored = load_purchase(tx, scope, purchase_id)?;
                let previous = stored.purchase.revision;
                if restore {
                    if stored.purchase.settled_record_id.is_some() {
                        return Err(PlanningError::new(PlanningErrorKind::StateConflict));
                    }
                    stored.purchase.settled_record_id = Some(record.record_id.clone());
                    if stored.purchase.archived_at_unix_ms.is_none() {
                        receipt.task_effect = complete_purchase_task(tx, scope, &mut stored, now)?;
                    }
                } else {
                    if stored.purchase.settled_record_id.as_deref()
                        != Some(record.record_id.as_str())
                    {
                        return Err(integrity());
                    }
                    stored.purchase.settled_record_id = None;
                    receipt.task_effect = undo_owned_task(tx, scope, &mut stored, now, true)?;
                    if stored.purchase.archived_at_unix_ms.is_some() {
                        if let Some(effect) = archive_owned_task(tx, scope, &mut stored, now)? {
                            receipt.task_effect = Some(effect);
                        }
                    }
                }
                touch_purchase(&mut stored, now)?;
                save_purchase(tx, scope, &stored, Some(previous))?;
                receipt.purchase = Some(stored.purchase);
            }
            save_record(tx, scope, &record, Some(previous))?;
            receipt.record = Some(record);
        }
        PlanningFinanceEntityKind::Budget => {
            let mut budget = load_budget(tx, scope, &precondition.target_id)?;
            check_revision(budget.revision, precondition)?;
            archive_state(budget.archived_at_unix_ms, restore)?;
            let previous = budget.revision;
            budget.revision = next_revision(previous)?;
            budget.updated_at_unix_ms = now.max(budget.updated_at_unix_ms);
            budget.archived_at_unix_ms = if restore {
                None
            } else {
                Some(budget.updated_at_unix_ms)
            };
            save_budget(tx, scope, &budget, Some(previous))?;
            receipt.budget = Some(budget);
        }
        PlanningFinanceEntityKind::Purchase => {
            let mut stored = load_purchase(tx, scope, &precondition.target_id)?;
            check_revision(stored.purchase.revision, precondition)?;
            archive_state(stored.purchase.archived_at_unix_ms, restore)?;
            let previous = stored.purchase.revision;
            touch_purchase(&mut stored, now)?;
            stored.purchase.archived_at_unix_ms = if restore {
                None
            } else {
                Some(stored.purchase.updated_at_unix_ms)
            };
            if restore {
                receipt.task_effect = undo_owned_task(tx, scope, &mut stored, now, false)?;
                if stored.purchase.settled_record_id.is_some()
                    && receipt.task_effect.as_ref().is_some_and(|effect| {
                        effect.kind == PlanningFinanceTaskEffectKind::Restored
                    })
                {
                    receipt.task_effect = complete_purchase_task(tx, scope, &mut stored, now)?;
                }
            } else if stored.purchase.settled_record_id.is_none() {
                receipt.task_effect = archive_owned_task(tx, scope, &mut stored, now)?;
            }
            // Archiving a plan never removes an actual historical expense.
            save_purchase(tx, scope, &stored, Some(previous))?;
            receipt.purchase = Some(stored.purchase);
        }
    }
    Ok(receipt)
}
fn validate_times(
    created: u64,
    updated: u64,
    revision: u64,
    archived: Option<u64>,
) -> Result<(), PlanningError> {
    if created == 0
        || updated < created
        || updated > i64::MAX as u64
        || revision == 0
        || revision > i64::MAX as u64
        || archived.is_some_and(|value| value < created || value > updated)
    {
        return Err(integrity());
    }
    Ok(())
}
fn validate_record(value: &PlanningFinanceRecord) -> Result<(), PlanningError> {
    let request = PlanningFinanceRecordCreateRequest {
        mutation_id: "validate".into(),
        amount: value.money.amount.clone(),
        currency: Some(value.money.currency.clone()),
        date: Some(value.date.clone()),
        time_zone: "UTC".into(),
        direction: value.direction,
        title: value.title.clone(),
        notes: value.notes.clone(),
        category: value.category.clone(),
        manual_conversion: value.manual_conversion.clone(),
    };
    request.validate().map_err(|_| integrity())?;
    valid_date("date", &value.date).map_err(|_| integrity())?;
    if money(&value.money).map_err(|_| integrity())? != value.money
        || manual_conversion(&value.manual_conversion).map_err(|_| integrity())?
            != value.manual_conversion
    {
        return Err(integrity());
    }
    if value.purchase_id.is_some() && value.direction != PlanningFinanceDirection::Expense {
        return Err(integrity());
    }
    validate_times(
        value.created_at_unix_ms,
        value.updated_at_unix_ms,
        value.revision,
        value.archived_at_unix_ms,
    )
}
fn validate_budget(value: &PlanningBudget) -> Result<(), PlanningError> {
    PlanningBudgetCreateRequest {
        mutation_id: "validate".into(),
        title: value.title.clone(),
        period_start_date: value.period_start_date.clone(),
        period_end_date: value.period_end_date.clone(),
        limit: value.limit.clone(),
        category: value.category.clone(),
    }
    .validate()
    .map_err(|_| integrity())?;
    valid_date("period_start_date", &value.period_start_date).map_err(|_| integrity())?;
    valid_date("period_end_date", &value.period_end_date).map_err(|_| integrity())?;
    if money(&value.limit).map_err(|_| integrity())? != value.limit {
        return Err(integrity());
    }
    validate_times(
        value.created_at_unix_ms,
        value.updated_at_unix_ms,
        value.revision,
        value.archived_at_unix_ms,
    )
}
fn validate_purchase(value: &PlanningPurchasePlan) -> Result<(), PlanningError> {
    let task = match &value.task_link {
        PlanningPurchaseTaskLink::None => PlanningPurchaseTaskRequest::None,
        PlanningPurchaseTaskLink::Existing { task_id }
        | PlanningPurchaseTaskLink::Dedicated { task_id } => {
            PlanningPurchaseTaskRequest::Existing {
                task_id: task_id.clone(),
            }
        }
    };
    PlanningPurchaseCreateRequest {
        mutation_id: "validate".into(),
        title: value.title.clone(),
        notes: value.notes.clone(),
        expected: value.expected.clone(),
        manual_conversion: value.manual_conversion.clone(),
        planned_date: value.planned_date.clone(),
        category: value.category.clone(),
        task,
    }
    .validate()
    .map_err(|_| integrity())?;
    if let Some(date) = &value.planned_date {
        valid_date("planned_date", date).map_err(|_| integrity())?;
    }
    if money(&value.expected).map_err(|_| integrity())? != value.expected
        || manual_conversion(&value.manual_conversion).map_err(|_| integrity())?
            != value.manual_conversion
    {
        return Err(integrity());
    }
    validate_times(
        value.created_at_unix_ms,
        value.updated_at_unix_ms,
        value.revision,
        value.archived_at_unix_ms,
    )
}
fn validate_receipt(value: &PlanningFinanceOperationReceipt) -> Result<(), PlanningError> {
    PlanningOperationGetRequest {
        mutation_id: value.mutation_id.clone(),
    }
    .validate()
    .map_err(|_| integrity())?;
    if value.change_cursor == 0
        || value.change_cursor > i64::MAX as u64
        || value.committed_at_unix_ms == 0
        || value.committed_at_unix_ms > i64::MAX as u64
        || (value.record.is_none()
            && value.purchase.is_none()
            && value.budget.is_none()
            && value.settings.is_none())
    {
        return Err(integrity());
    }
    if let Some(value) = &value.record {
        validate_record(value)?;
    }
    if let Some(value) = &value.budget {
        validate_budget(value)?;
    }
    if let Some(value) = &value.purchase {
        validate_purchase(value)?;
    }
    if let Some(value) = &value.task_effect {
        crate::calendar::validate_item(&value.task).map_err(|_| integrity())?;
    }
    if let Some(value) = &value.settings {
        currency_exponent(&value.default_currency).map_err(|_| integrity())?;
        if value.revision == 0 || value.updated_at_unix_ms.is_none() {
            return Err(integrity());
        }
    }
    Ok(())
}

fn budget_status(
    tx: &mut Transaction<'_>,
    scope: &PlanningScope,
    budget: PlanningBudget,
) -> Result<PlanningBudgetStatus, PlanningError> {
    let row=tx.query_one("SELECT COALESCE(SUM(effective_amount),0)::text AS expense FROM yichen_planning.finance_records WHERE scope_id=$1 AND NOT archived AND direction='expense' AND entry_date >= $2 AND entry_date < $3 AND effective_currency=$4 AND ($5::text IS NULL OR category=$5)",&[&scope.workspace_id(),&budget.period_start_date,&budget.period_end_date,&budget.limit.currency,&budget.category]).map_err(storage)?;
    budget_status_from_expense(budget, &field::<String>(&row, "expense")?)
}
fn budget_status_from_expense(
    budget: PlanningBudget,
    expense: &str,
) -> Result<PlanningBudgetStatus, PlanningError> {
    let exponent = currency_exponent(&budget.limit.currency).map_err(|_| integrity())?;
    let expense = scaled_amount(expense, exponent, false).map_err(|_| integrity())?;
    let limit = scaled_amount(&budget.limit.amount, exponent, true).map_err(|_| integrity())?;
    Ok(PlanningBudgetStatus {
        budget,
        expense: formatted_amount(expense, exponent),
        remaining: formatted_amount(limit.checked_sub(expense).ok_or_else(integrity)?, exponent),
        exceeded: expense > limit,
    })
}
fn archive_filter(value: PlanningArchiveFilter) -> Option<bool> {
    match value {
        PlanningArchiveFilter::Active => Some(false),
        PlanningArchiveFilter::Archived => Some(true),
        PlanningArchiveFilter::All => None,
    }
}
fn read_cursor(
    page: &PageRequest,
    change_cursor: u64,
    query_hash: &[u8],
) -> Result<Option<FinanceCursor>, PlanningError> {
    let cursor = page
        .cursor
        .as_deref()
        .map(|value| {
            serde_json::from_str::<FinanceCursor>(value)
                .map_err(|_| PlanningError::invalid("page.cursor"))
        })
        .transpose()?;
    if let Some(cursor) = &cursor {
        if cursor.version != 1
            || cursor.query_hash != query_hash
            || cursor.entity_id.is_empty()
            || cursor.entity_id.len() > 128
            || valid_date("page.cursor", &cursor.date).is_err()
        {
            return Err(PlanningError::invalid("page.cursor"));
        }
        if cursor.change_cursor != change_cursor {
            return Err(PlanningError::new(PlanningErrorKind::CursorExpired));
        }
    }
    Ok(cursor)
}
fn finish_page(
    rows: &mut Vec<postgres::Row>,
    limit: u32,
    change_cursor: u64,
    query_hash: Vec<u8>,
    date_column: &str,
    id_column: &str,
) -> Result<Option<String>, PlanningError> {
    if rows.len() <= limit as usize {
        return Ok(None);
    }
    rows.pop();
    let row = rows.last().ok_or_else(integrity)?;
    Ok(Some(
        serde_json::to_string(&FinanceCursor {
            version: 1,
            change_cursor,
            query_hash,
            date: field(row, date_column)?,
            entity_id: field(row, id_column)?,
        })
        .map_err(|_| integrity())?,
    ))
}
fn empty_day(date: String) -> PlanningFinanceDaySummary {
    PlanningFinanceDaySummary {
        date,
        totals: Vec::new(),
        planned: Vec::new(),
        record_count: 0,
        unsettled_purchase_count: 0,
    }
}
fn currency_totals(
    currency: &str,
    income: i128,
    expense: i128,
) -> Result<PlanningCurrencyTotals, PlanningError> {
    let exponent = currency_exponent(currency).map_err(|_| integrity())?;
    Ok(PlanningCurrencyTotals {
        currency: currency.into(),
        income: formatted_amount(income, exponent),
        expense: formatted_amount(expense, exponent),
        net: formatted_amount(income.checked_sub(expense).ok_or_else(integrity)?, exponent),
    })
}
