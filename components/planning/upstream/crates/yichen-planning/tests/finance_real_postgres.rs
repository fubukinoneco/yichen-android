use std::fs;
use std::path::PathBuf;
use std::sync::{Arc, Barrier};

use postgres::Client;
use uuid::Uuid;
use yichen_contracts::*;
use yichen_planning::{
    PlanningErrorKind, PlanningScope, PostgresPlanningService, planning_migration_set,
};
use yichen_postgres_runtime::{
    BootstrapCredential, DatabaseTarget, PostgresClusterInitializer, PostgresProcessManager,
    WorkspaceDatabaseKey,
};
use yichen_runtime::StopReason;

const NOW: u64 = 1_790_841_600_000;

struct TestRoot(PathBuf);
impl TestRoot {
    fn new() -> Self {
        let base = PathBuf::from(env!("CARGO_MANIFEST_DIR"))
            .join("../../var/test/planning-finance-postgres");
        fs::create_dir_all(&base).expect("isolated base");
        let base = base.canonicalize().expect("canonical base");
        let path = base.join(Uuid::new_v4().simple().to_string());
        fs::create_dir(&path).expect("isolated root");
        let path = path.canonicalize().expect("canonical root");
        assert!(path.starts_with(base));
        Self(path)
    }
}
impl Drop for TestRoot {
    fn drop(&mut self) {
        if let Err(error) = fs::remove_dir_all(&self.0) {
            eprintln!("isolated finance test cleanup failed: {error}");
        }
    }
}

#[test]
#[ignore = "requires the prepared PostgreSQL runtime; creates only an isolated test cluster"]
fn finance_real_storage_closes_exact_money_purchase_and_recovery_contracts() {
    let runtime = PathBuf::from(std::env::var_os("YICHEN_POSTGRES_RUNTIME").expect("runtime env"))
        .canonicalize()
        .expect("runtime");
    let root = TestRoot::new();
    let cluster = root.0.join("cluster");
    let credential = BootstrapCredential::from_secret("b".repeat(64)).expect("test credential");
    PostgresClusterInitializer::new(&runtime, &cluster)
        .expect("initializer")
        .initialize(&credential)
        .expect("isolated cluster");
    let mut manager = PostgresProcessManager::new(&runtime, &cluster, credential).expect("manager");
    manager.start().expect("start");
    let key = WorkspaceDatabaseKey::new("b".repeat(32)).expect("database key");
    let target = DatabaseTarget::workspace(&key);
    let scope = PlanningScope::new("finance-a").expect("scope");
    let first_record;
    {
        let catalog = manager.database_catalog().expect("catalog");
        catalog.ensure_workspace_database(&key).expect("database");
        let migrations = planning_migration_set().expect("migrations");
        assert_eq!(
            catalog
                .apply_migrations(&target, &migrations)
                .expect("apply")
                .applied_versions,
            vec![1, 2, 3, 4, 5]
        );
        assert!(
            catalog
                .apply_migrations(&target, &migrations)
                .expect("repeat migrations")
                .applied_versions
                .is_empty()
        );
        let service = PostgresPlanningService::new(catalog.connect(&target).expect("connect"));
        let mut probe = catalog.connect(&target).expect("probe");
        assert_empty_reads(&service, &scope, &mut probe);
        first_record = assert_money_defaults_conversion_and_budgets(&service, &scope);
        assert_purchase_atomicity(&service, &scope, &mut probe);
        assert_metadata_archive_and_recurrence_protection(&service, &scope);
        assert_other_scope_and_cursor_fences(&service, &scope, &first_record);
        assert_two_connection_replay(
            catalog.connect(&target).expect("one"),
            catalog.connect(&target).expect("two"),
            &scope,
        );
    }
    manager.stop(StopReason::ApplicationShutdown).expect("stop");
    manager.start().expect("restart");
    {
        let catalog = manager.database_catalog().expect("restarted catalog");
        let service = PostgresPlanningService::new(catalog.connect(&target).expect("reconnect"));
        let receipt = service
            .finance_operation_get(
                &scope,
                PlanningOperationGetRequest {
                    mutation_id: "decimal-1".into(),
                },
            )
            .expect("operation survives restart")
            .receipt
            .expect("receipt");
        assert_eq!(receipt.record.as_ref(), Some(&first_record));
        let replay = service
            .finance_record_create(&scope, NOW + 1000, record_request("decimal-1", "0.1", None))
            .expect("replay after restart");
        assert!(replay.replayed);
        assert_eq!(replay.receipt, receipt);
    }
    manager
        .stop(StopReason::ApplicationShutdown)
        .expect("final stop");
}

fn range() -> PlanningDateRange {
    PlanningDateRange {
        start_date: "2026-10-01".into(),
        end_date: "2026-11-01".into(),
        time_zone: "Asia/Hong_Kong".into(),
    }
}
fn page(limit: u32) -> PageRequest {
    PageRequest {
        cursor: None,
        limit,
    }
}
fn money(currency: &str, amount: &str) -> PlanningMoney {
    PlanningMoney {
        currency: currency.into(),
        amount: amount.into(),
    }
}
fn record_request(
    id: &str,
    amount: &str,
    currency: Option<&str>,
) -> PlanningFinanceRecordCreateRequest {
    PlanningFinanceRecordCreateRequest {
        mutation_id: id.into(),
        amount: amount.into(),
        currency: currency.map(str::to_owned),
        date: Some("2026-10-01".into()),
        time_zone: "Asia/Hong_Kong".into(),
        direction: PlanningFinanceDirection::Expense,
        title: String::new(),
        notes: String::new(),
        category: None,
        manual_conversion: None,
    }
}
fn precondition(kind: &str, id: &str, revision: u64) -> RevisionedWritePrecondition {
    RevisionedWritePrecondition {
        target_type: kind.into(),
        target_id: id.into(),
        expected_revision: revision,
    }
}
fn stats(
    service: &PostgresPlanningService,
    scope: &PlanningScope,
) -> PlanningFinanceStatisticsResult {
    service
        .finance_statistics(
            scope,
            PlanningFinanceStatisticsRequest {
                range: range(),
                category: None,
            },
        )
        .expect("statistics")
}
fn expense(summary: &PlanningFinanceStatisticsResult, currency: &str) -> String {
    summary
        .totals
        .iter()
        .find(|value| value.currency == currency)
        .map(|value| value.expense.clone())
        .unwrap_or_else(|| "missing".into())
}
fn get_purchase(
    service: &PostgresPlanningService,
    scope: &PlanningScope,
    id: &str,
) -> PlanningPurchasePlan {
    match service
        .finance_get(
            scope,
            PlanningFinanceGetRequest {
                kind: PlanningFinanceEntityKind::Purchase,
                entity_id: id.into(),
            },
        )
        .expect("purchase")
        .entity
    {
        PlanningFinanceEntity::Purchase(value) => value,
        _ => panic!("purchase kind"),
    }
}
fn get_task(service: &PostgresPlanningService, scope: &PlanningScope, id: &str) -> PlanningItem {
    service
        .get(scope, PlanningItemGetRequest { item_id: id.into() })
        .expect("task")
        .item
}
fn assert_empty_reads(
    service: &PostgresPlanningService,
    scope: &PlanningScope,
    probe: &mut Client,
) {
    assert_eq!(
        service
            .finance_settings_get(scope)
            .expect("default settings")
            .settings,
        PlanningFinanceSettings {
            default_currency: "CNY".into(),
            revision: 0,
            updated_at_unix_ms: None
        }
    );
    assert!(stats(service, scope).days.is_empty());
    assert!(
        service
            .finance_records_list(
                scope,
                PlanningFinanceRecordsListRequest {
                    range: range(),
                    page: page(20),
                    archive: PlanningArchiveFilter::Active,
                    direction: None,
                    effective_currency: None,
                    category: None
                }
            )
            .expect("empty records")
            .records
            .is_empty()
    );
    assert!(
        service
            .finance_budgets_list(
                scope,
                PlanningBudgetsListRequest {
                    range: range(),
                    page: page(20),
                    archive: PlanningArchiveFilter::Active
                }
            )
            .expect("empty budgets")
            .budgets
            .is_empty()
    );
    assert!(
        service
            .finance_purchases_list(
                scope,
                PlanningPurchasesListRequest {
                    range: None,
                    page: page(20),
                    archive: PlanningArchiveFilter::Active,
                    settled: None
                }
            )
            .expect("empty purchases")
            .purchases
            .is_empty()
    );
    assert_eq!(
        probe
            .query_one(
                "SELECT COUNT(*)::bigint AS count FROM yichen_planning.scope_state",
                &[]
            )
            .expect("read probe")
            .get::<_, i64>("count"),
        0
    );
}
fn assert_money_defaults_conversion_and_budgets(
    service: &PostgresPlanningService,
    scope: &PlanningScope,
) -> PlanningFinanceRecord {
    let first = service
        .finance_record_create(scope, NOW, record_request("decimal-1", "0.1", None))
        .expect("record 0.1")
        .receipt
        .record
        .expect("record");
    service
        .finance_record_create(scope, NOW, record_request("decimal-2", "0.2", None))
        .expect("record 0.2");
    service
        .finance_record_create(scope, NOW, record_request("usd-original", "2", Some("USD")))
        .expect("unconverted USD");
    service
        .finance_record_create(
            scope,
            NOW,
            record_request("jpy-original", "12", Some("JPY")),
        )
        .expect("JPY");
    service
        .finance_record_create(
            scope,
            NOW,
            record_request("bhd-original", "1.001", Some("BHD")),
        )
        .expect("three-decimal currency");
    let mut converted = record_request("usd-manual", "1", Some("USD"));
    converted.manual_conversion = Some(money("CNY", "7.12"));
    converted.category = Some("food".into());
    let converted = service
        .finance_record_create(scope, NOW, converted)
        .expect("manual conversion")
        .receipt
        .record
        .expect("converted record");
    assert_eq!(converted.money, money("USD", "1.00"));
    assert_eq!(expense(&stats(service, scope), "CNY"), "7.42");
    assert_eq!(expense(&stats(service, scope), "USD"), "2.00");
    assert_eq!(expense(&stats(service, scope), "JPY"), "12");
    assert_eq!(expense(&stats(service, scope), "BHD"), "1.001");
    assert_eq!(stats(service, scope).days.len(), 1);

    let budget = service
        .finance_budget_create(
            scope,
            NOW,
            PlanningBudgetCreateRequest {
                mutation_id: "budget-cny".into(),
                title: "Food".into(),
                period_start_date: "2026-10-01".into(),
                period_end_date: "2026-11-01".into(),
                limit: money("CNY", "7"),
                category: Some("food".into()),
            },
        )
        .expect("budget")
        .receipt
        .budget
        .expect("budget");
    let list = service
        .finance_budgets_list(
            scope,
            PlanningBudgetsListRequest {
                range: range(),
                page: page(20),
                archive: PlanningArchiveFilter::Active,
            },
        )
        .expect("budget expense");
    assert_eq!(list.budgets[0].expense, "7.12");
    assert_eq!(list.budgets[0].remaining, "-0.12");
    assert!(list.budgets[0].exceeded);
    let budget_updated = service
        .finance_budget_update(
            scope,
            NOW,
            PlanningBudgetUpdateRequest {
                mutation_id: "budget-cny-edit".into(),
                precondition: precondition(
                    "planning.finance.budget",
                    &budget.budget_id,
                    budget.revision,
                ),
                title: "Food".into(),
                period_start_date: budget.period_start_date.clone(),
                period_end_date: budget.period_end_date.clone(),
                limit: money("CNY", "8"),
                category: Some("food".into()),
            },
        )
        .expect("budget edit")
        .receipt
        .budget
        .expect("updated budget");
    assert_eq!(budget_updated.revision, 2);

    let update = PlanningFinanceRecordUpdateRequest {
        mutation_id: "clear-manual".into(),
        precondition: precondition(
            "planning.finance.record",
            &converted.record_id,
            converted.revision,
        ),
        money: converted.money.clone(),
        manual_conversion: None,
        date: converted.date.clone(),
        direction: converted.direction,
        title: String::new(),
        notes: String::new(),
        category: converted.category.clone(),
    };
    service
        .finance_record_update(scope, NOW, update.clone())
        .expect("explicit clear manual conversion");
    assert_eq!(expense(&stats(service, scope), "CNY"), "0.30");
    assert_eq!(expense(&stats(service, scope), "USD"), "3.00");
    let mut stale = update;
    stale.mutation_id = "stale-record".into();
    assert_eq!(
        service
            .finance_record_update(scope, NOW, stale)
            .expect_err("stale CAS")
            .kind(),
        PlanningErrorKind::RevisionConflict
    );
    let mut changed = record_request("decimal-1", "9", None);
    assert_eq!(
        service
            .finance_record_create(scope, NOW, changed.clone())
            .expect_err("changed replay input")
            .kind(),
        PlanningErrorKind::MutationConflict
    );
    changed.mutation_id = "invalid-jpy".into();
    changed.currency = Some("JPY".into());
    changed.amount = "1.1".into();
    assert_eq!(
        service
            .finance_record_create(scope, NOW, changed)
            .expect_err("no silent rounding")
            .kind(),
        PlanningErrorKind::InvalidRequest
    );
    service
        .finance_settings_update(
            scope,
            NOW,
            PlanningFinanceSettingsUpdateRequest {
                mutation_id: "default-usd".into(),
                expected_revision: 0,
                default_currency: "USD".into(),
            },
        )
        .expect("new default");
    let mut quick = record_request("default-next", "1", None);
    quick.date = None;
    let next = service
        .finance_record_create(scope, NOW, quick)
        .expect("amount-only defaults")
        .receipt
        .record
        .expect("new default record");
    assert_eq!(next.money.currency, "USD");
    assert_eq!(next.date, "2026-10-01");
    assert_eq!(first.money.currency, "CNY");
    assert_eq!(
        service
            .finance_settings_update(
                scope,
                NOW,
                PlanningFinanceSettingsUpdateRequest {
                    mutation_id: "default-stale".into(),
                    expected_revision: 0,
                    default_currency: "CNY".into()
                }
            )
            .expect_err("settings CAS")
            .kind(),
        PlanningErrorKind::RevisionConflict
    );

    let mut large = record_request("above-js-safe", "9007199254740993.01", Some("CNY"));
    large.date = Some("2026-10-02".into());
    service
        .finance_record_create(scope, NOW, large)
        .expect("exact large decimal");
    let summary = stats(service, scope);
    assert_eq!(expense(&summary, "CNY"), "9007199254740993.31");
    let exact = summary
        .days
        .iter()
        .find(|value| value.date == "2026-10-02")
        .expect("large record date");
    assert_eq!(exact.totals[0].expense, "9007199254740993.01");
    first
}

fn purchase_request(id: &str, task: PlanningPurchaseTaskRequest) -> PlanningPurchaseCreateRequest {
    PlanningPurchaseCreateRequest {
        mutation_id: id.into(),
        title: "Buy".into(),
        notes: String::new(),
        expected: money("USD", "5"),
        manual_conversion: None,
        planned_date: Some("2026-10-03".into()),
        category: None,
        task,
    }
}
fn settle_request(id: &str, purchase: &PlanningPurchasePlan) -> PlanningPurchaseSettleRequest {
    PlanningPurchaseSettleRequest {
        mutation_id: id.into(),
        precondition: precondition(
            "planning.finance.purchase",
            &purchase.purchase_id,
            purchase.revision,
        ),
        actual: money("USD", "5"),
        manual_conversion: Some(money("CNY", "35")),
        date: Some("2026-10-03".into()),
        time_zone: "Asia/Hong_Kong".into(),
        notes: String::new(),
    }
}
fn record_archive(
    service: &PostgresPlanningService,
    scope: &PlanningScope,
    id: &str,
    record: &PlanningFinanceRecord,
) -> PlanningFinanceMutationResult {
    service
        .finance_archive(
            scope,
            NOW + 10,
            PlanningFinanceArchiveRequest {
                mutation_id: id.into(),
                kind: PlanningFinanceEntityKind::Record,
                precondition: precondition(
                    "planning.finance.record",
                    &record.record_id,
                    record.revision,
                ),
            },
        )
        .expect("archive settled record")
}
fn assert_purchase_atomicity(
    service: &PostgresPlanningService,
    scope: &PlanningScope,
    probe: &mut Client,
) {
    let created = service
        .finance_purchase_create(
            scope,
            NOW,
            purchase_request(
                "purchase-dedicated",
                PlanningPurchaseTaskRequest::CreateDedicated,
            ),
        )
        .expect("purchase and task atomically");
    let original_task = created.receipt.task_effect.expect("dedicated task").task;
    let mut purchase = created.receipt.purchase.expect("purchase");
    assert!(matches!(
        purchase.task_link,
        PlanningPurchaseTaskLink::Dedicated { .. }
    ));
    assert_eq!(original_task.task_date, purchase.planned_date);
    assert_eq!(
        stats(service, scope)
            .planned
            .iter()
            .find(|value| value.currency == "USD")
            .expect("future separate")
            .amount,
        "5.00"
    );
    let request = settle_request("settle-dedicated", &purchase);
    let settled = service
        .finance_purchase_settle(scope, NOW + 1, request.clone())
        .expect("settle");
    assert_eq!(
        settled
            .receipt
            .task_effect
            .as_ref()
            .expect("completion")
            .kind,
        PlanningFinanceTaskEffectKind::Completed
    );
    let record = settled.receipt.record.clone().expect("actual record");
    purchase = settled.receipt.purchase.clone().expect("settled purchase");
    assert_eq!(
        get_task(service, scope, &original_task.item_id).task_status,
        Some(PlanningTaskStatus::Completed)
    );
    let replay = service
        .finance_purchase_settle(scope, NOW + 2, request)
        .expect("same settlement replay");
    assert!(replay.replayed);
    assert_eq!(replay.receipt, settled.receipt);
    assert_eq!(probe.query_one("SELECT COUNT(*)::bigint AS count FROM yichen_planning.finance_records WHERE scope_id=$1 AND purchase_id=$2 AND NOT archived",&[&scope.workspace_id(),&purchase.purchase_id]).expect("single actual record").get::<_,i64>("count"),1);
    assert_eq!(
        service
            .finance_purchase_settle(
                scope,
                NOW + 3,
                settle_request("settle-again-new-id", &purchase)
            )
            .expect_err("new mutation cannot resettle")
            .kind(),
        PlanningErrorKind::StateConflict
    );

    let cancelled = record_archive(service, scope, "cancel-dedicated", &record);
    let cancelled_record = cancelled.receipt.record.expect("cancelled");
    purchase = cancelled.receipt.purchase.expect("unsettled");
    assert_eq!(purchase.settled_record_id, None);
    assert_eq!(
        cancelled
            .receipt
            .task_effect
            .expect("reopen only owned revision")
            .kind,
        PlanningFinanceTaskEffectKind::Reopened
    );
    assert_eq!(
        get_task(service, scope, &original_task.item_id).task_status,
        Some(PlanningTaskStatus::Todo)
    );
    let restored = service
        .finance_restore(
            scope,
            NOW + 11,
            PlanningFinanceRestoreRequest {
                mutation_id: "restore-settled-record".into(),
                kind: PlanningFinanceEntityKind::Record,
                precondition: precondition(
                    "planning.finance.record",
                    &cancelled_record.record_id,
                    cancelled_record.revision,
                ),
            },
        )
        .expect("restore reattaches exact record");
    let restored_record = restored.receipt.record.expect("restored record");
    assert_eq!(
        restored.receipt.task_effect.expect("complete again").kind,
        PlanningFinanceTaskEffectKind::Completed
    );
    let completed_task = get_task(service, scope, &original_task.item_id);
    let manual = service
        .update_task(
            scope,
            NOW + 12,
            PlanningTaskUpdateRequest {
                mutation_id: "manual-after-complete".into(),
                precondition: precondition(
                    "planning.item",
                    &completed_task.item_id,
                    completed_task.revision,
                ),
                title: "User changed task".into(),
                notes: completed_task.notes.clone(),
                parent_task_id: completed_task.parent_task_id.clone(),
                task_date: completed_task.task_date.clone(),
            },
        )
        .expect("user edit after settlement")
        .receipt
        .item;
    let cancelled = record_archive(service, scope, "cancel-after-user-edit", &restored_record);
    assert_eq!(
        cancelled
            .receipt
            .task_effect
            .expect("manual changes protected")
            .kind,
        PlanningFinanceTaskEffectKind::PreservedModified
    );
    assert_eq!(get_task(service, scope, &manual.item_id), manual);
    let old_record = cancelled.receipt.record.expect("old archived record");
    purchase = cancelled.receipt.purchase.expect("unsettled purchase");
    let replacement = service
        .finance_purchase_settle(
            scope,
            NOW + 20,
            settle_request("replacement-settlement", &purchase),
        )
        .expect("new actual settlement");
    assert!(
        replacement
            .receipt
            .record
            .as_ref()
            .expect("new record")
            .record_id
            != old_record.record_id
    );
    assert_eq!(
        service
            .finance_restore(
                scope,
                NOW + 21,
                PlanningFinanceRestoreRequest {
                    mutation_id: "cannot-double-restore".into(),
                    kind: PlanningFinanceEntityKind::Record,
                    precondition: precondition(
                        "planning.finance.record",
                        &old_record.record_id,
                        old_record.revision
                    )
                }
            )
            .expect_err("old record cannot create second actual expense")
            .kind(),
        PlanningErrorKind::StateConflict
    );

    let manual_task = service
        .create_task(
            scope,
            NOW,
            PlanningTaskCreateRequest {
                mutation_id: "manual-purchase-task".into(),
                title: "Ordinary task".into(),
                notes: String::new(),
                parent_task_id: None,
                task_date: None,
            },
        )
        .expect("ordinary task")
        .receipt
        .item;
    let linked = service
        .finance_purchase_create(
            scope,
            NOW,
            purchase_request(
                "purchase-manual-link",
                PlanningPurchaseTaskRequest::Existing {
                    task_id: manual_task.item_id.clone(),
                },
            ),
        )
        .expect("manual link")
        .receipt
        .purchase
        .expect("linked purchase");
    let settled = service
        .finance_purchase_settle(scope, NOW, settle_request("settle-manual-link", &linked))
        .expect("settle manual link");
    assert!(settled.receipt.task_effect.is_none());
    assert_eq!(get_task(service, scope, &manual_task.item_id), manual_task);

    let before: i64 = probe
        .query_one(
            "SELECT COUNT(*)::bigint AS count FROM yichen_planning.items WHERE scope_id=$1",
            &[&scope.workspace_id()],
        )
        .expect("count before")
        .get("count");
    let mut invalid = purchase_request(
        "rollback-invalid-currency",
        PlanningPurchaseTaskRequest::CreateDedicated,
    );
    invalid.expected.currency = "ZZZ".into();
    assert_eq!(
        service
            .finance_purchase_create(scope, NOW, invalid)
            .expect_err("invalid money after tentative task write must rollback")
            .kind(),
        PlanningErrorKind::InvalidRequest
    );
    assert_eq!(
        probe
            .query_one(
                "SELECT COUNT(*)::bigint AS count FROM yichen_planning.items WHERE scope_id=$1",
                &[&scope.workspace_id()]
            )
            .expect("count after")
            .get::<_, i64>("count"),
        before
    );
    assert!(
        service
            .finance_operation_get(
                scope,
                PlanningOperationGetRequest {
                    mutation_id: "rollback-invalid-currency".into()
                }
            )
            .expect("no false receipt")
            .receipt
            .is_none()
    );

    let created = service
        .finance_purchase_create(
            scope,
            NOW,
            purchase_request(
                "archive-purchase",
                PlanningPurchaseTaskRequest::CreateDedicated,
            ),
        )
        .expect("unsettled dedicated");
    let task = created.receipt.task_effect.expect("new task").task;
    let purchase = created.receipt.purchase.expect("new purchase");
    let archive = service
        .finance_archive(
            scope,
            NOW + 1,
            PlanningFinanceArchiveRequest {
                mutation_id: "archive-purchase-action".into(),
                kind: PlanningFinanceEntityKind::Purchase,
                precondition: precondition(
                    "planning.finance.purchase",
                    &purchase.purchase_id,
                    purchase.revision,
                ),
            },
        )
        .expect("archive purchase closes dedicated task");
    assert_eq!(
        archive.receipt.task_effect.expect("archive task").kind,
        PlanningFinanceTaskEffectKind::Archived
    );
    assert!(
        get_task(service, scope, &task.item_id)
            .archived_at_unix_ms
            .is_some()
    );
    let archived = archive.receipt.purchase.expect("archived plan");
    let restored = service
        .finance_restore(
            scope,
            NOW + 2,
            PlanningFinanceRestoreRequest {
                mutation_id: "restore-purchase-action".into(),
                kind: PlanningFinanceEntityKind::Purchase,
                precondition: precondition(
                    "planning.finance.purchase",
                    &archived.purchase_id,
                    archived.revision,
                ),
            },
        )
        .expect("restore purchase task");
    assert_eq!(
        restored.receipt.task_effect.expect("restore task").kind,
        PlanningFinanceTaskEffectKind::Restored
    );
    assert_eq!(
        get_purchase(service, scope, &purchase.purchase_id).archived_at_unix_ms,
        None
    );
    assert_eq!(
        get_task(service, scope, &task.item_id).archived_at_unix_ms,
        None
    );
}

fn assert_other_scope_and_cursor_fences(
    service: &PostgresPlanningService,
    scope: &PlanningScope,
    record: &PlanningFinanceRecord,
) {
    let other = PlanningScope::new("finance-b").expect("other scope");
    assert_eq!(
        service
            .finance_get(
                &other,
                PlanningFinanceGetRequest {
                    kind: PlanningFinanceEntityKind::Record,
                    entity_id: record.record_id.clone()
                }
            )
            .expect_err("other scope cannot read")
            .kind(),
        PlanningErrorKind::NotFound
    );
    assert!(
        service
            .finance_operation_get(
                &other,
                PlanningOperationGetRequest {
                    mutation_id: "decimal-1".into()
                }
            )
            .expect("other receipt")
            .receipt
            .is_none()
    );
    assert!(
        service
            .finance_operation_get(
                scope,
                PlanningOperationGetRequest {
                    mutation_id: "manual-purchase-task".into()
                }
            )
            .expect("other kind receipt")
            .receipt
            .is_none()
    );
    assert!(
        service
            .operation(
                scope,
                PlanningOperationGetRequest {
                    mutation_id: "decimal-1".into()
                }
            )
            .expect("base operation does not misdecode finance receipt")
            .receipt
            .is_none()
    );
    let mut query = PlanningFinanceRecordsListRequest {
        range: range(),
        page: page(1),
        archive: PlanningArchiveFilter::Active,
        direction: None,
        effective_currency: None,
        category: None,
    };
    let first = service
        .finance_records_list(scope, query.clone())
        .expect("page one");
    query.page.cursor = first.next_cursor.clone();
    assert!(query.page.cursor.is_some());
    let next = service
        .finance_records_list(scope, query.clone())
        .expect("page two");
    assert_ne!(first.records[0].record_id, next.records[0].record_id);
    assert_eq!(
        service
            .finance_records_list(&other, query.clone())
            .expect_err("cursor query bound to scope")
            .kind(),
        PlanningErrorKind::InvalidRequest
    );
    service
        .finance_record_create(
            scope,
            NOW,
            record_request("expire-finance-cursor", "1", Some("JPY")),
        )
        .expect("changed cursor");
    assert_eq!(
        service
            .finance_records_list(scope, query)
            .expect_err("stale page cursor")
            .kind(),
        PlanningErrorKind::CursorExpired
    );
}

fn assert_metadata_archive_and_recurrence_protection(
    service: &PostgresPlanningService,
    scope: &PlanningScope,
) {
    let created = service
        .finance_purchase_create(
            scope,
            NOW,
            purchase_request(
                "purchase-metadata",
                PlanningPurchaseTaskRequest::CreateDedicated,
            ),
        )
        .expect("metadata purchase");
    let task = created.receipt.task_effect.expect("dedicated").task;
    let purchase = created.receipt.purchase.expect("purchase");
    let updated = service
        .finance_purchase_update(
            scope,
            NOW + 1,
            PlanningPurchaseUpdateRequest {
                mutation_id: "purchase-metadata-edit".into(),
                precondition: precondition(
                    "planning.finance.purchase",
                    &purchase.purchase_id,
                    purchase.revision,
                ),
                title: "Updated purchase".into(),
                notes: String::new(),
                expected: purchase.expected,
                manual_conversion: None,
                planned_date: Some("2026-10-04".into()),
                category: None,
            },
        )
        .expect("purchase metadata propagates only owned task");
    assert_eq!(
        updated
            .receipt
            .task_effect
            .expect("task metadata updated")
            .kind,
        PlanningFinanceTaskEffectKind::Updated
    );
    let current_task = get_task(service, scope, &task.item_id);
    assert_eq!(current_task.task_date.as_deref(), Some("2026-10-04"));
    assert_eq!(current_task.title, "Updated purchase");
    let purchase = updated.receipt.purchase.expect("updated purchase");
    let recurrence_error = service
        .set_recurrence(
            scope,
            NOW + 2,
            PlanningRecurrenceSetRequest {
                mutation_id: "purchase-user-recurrence".into(),
                item_id: task.item_id.clone(),
                expected_series_revision: None,
                rule: PlanningRecurrenceRule::Interval {
                    frequency: PlanningRepeatFrequency::Weekly,
                    interval: 1,
                    weekdays: Vec::new(),
                    month_days: Vec::new(),
                    count: Some(3),
                    until_date: None,
                },
                anchor_schedule: PlanningSchedule::AllDay {
                    start_date: "2026-10-04".into(),
                    end_date: "2026-10-05".into(),
                },
                time_zone: "Asia/Hong_Kong".into(),
            },
        )
        .expect_err("tasks do not own recurrence");
    assert_eq!(recurrence_error.kind(), PlanningErrorKind::ItemKindMismatch);
    assert_eq!(service.create_task(scope, NOW + 2, PlanningTaskCreateRequest {
        mutation_id: "child-of-dedicated".into(), title: "Forbidden child".into(), notes: String::new(),
        parent_task_id: Some(task.item_id.clone()), task_date: None,
    }).expect_err("dedicated purchasing task cannot become a parent").kind(), PlanningErrorKind::StateConflict);
    let ordinary = service.create_task(scope, NOW + 2, PlanningTaskCreateRequest {
        mutation_id: "ordinary-parent".into(), title: "Ordinary parent".into(), notes: String::new(),
        parent_task_id: None, task_date: None,
    }).expect("ordinary root").receipt.item;
    assert_eq!(service.update_task(scope, NOW + 2, PlanningTaskUpdateRequest {
        mutation_id: "reparent-dedicated".into(), precondition: precondition("planning.item", &current_task.item_id, current_task.revision),
        title: current_task.title.clone(), notes: current_task.notes.clone(),
        parent_task_id: Some(ordinary.item_id), task_date: current_task.task_date.clone(),
    }).expect_err("dedicated purchasing task stays an independent leaf").kind(), PlanningErrorKind::StateConflict);
    let settled = service
        .finance_purchase_settle(
            scope,
            NOW + 3,
            settle_request("settle-user-recurrence", &purchase),
        )
        .expect("expense completes only the dedicated leaf");
    assert_eq!(
        settled
            .receipt
            .task_effect
            .expect("dedicated completion")
            .kind,
        PlanningFinanceTaskEffectKind::Completed
    );
    assert_eq!(get_task(service, scope, &task.item_id).task_status, Some(PlanningTaskStatus::Completed));

    let created = service
        .finance_purchase_create(
            scope,
            NOW,
            purchase_request(
                "purchase-archived-history",
                PlanningPurchaseTaskRequest::CreateDedicated,
            ),
        )
        .expect("archived history purchase");
    let task = created.receipt.task_effect.expect("history task").task;
    let purchase = created.receipt.purchase.expect("history purchase");
    let settled = service
        .finance_purchase_settle(
            scope,
            NOW + 1,
            settle_request("settle-archived-history", &purchase),
        )
        .expect("settled history");
    let record = settled.receipt.record.expect("historical expense");
    let purchase = settled.receipt.purchase.expect("settled history purchase");
    let archived = service
        .finance_archive(
            scope,
            NOW + 2,
            PlanningFinanceArchiveRequest {
                mutation_id: "archive-settled-plan".into(),
                kind: PlanningFinanceEntityKind::Purchase,
                precondition: precondition(
                    "planning.finance.purchase",
                    &purchase.purchase_id,
                    purchase.revision,
                ),
            },
        )
        .expect("archive plan does not archive expense");
    assert!(archived.receipt.record.is_none());
    match service
        .finance_get(
            scope,
            PlanningFinanceGetRequest {
                kind: PlanningFinanceEntityKind::Record,
                entity_id: record.record_id.clone(),
            },
        )
        .expect("expense remains")
        .entity
    {
        PlanningFinanceEntity::Record(value) => assert!(value.archived_at_unix_ms.is_none()),
        _ => panic!("record"),
    }
    let cancelled = record_archive(service, scope, "archive-expense-in-archived-plan", &record);
    assert_eq!(
        cancelled
            .receipt
            .task_effect
            .expect("unsettled archived plan keeps task archived")
            .kind,
        PlanningFinanceTaskEffectKind::Archived
    );
    let cancelled_record = cancelled.receipt.record.expect("archived expense");
    assert!(
        get_task(service, scope, &task.item_id)
            .archived_at_unix_ms
            .is_some()
    );
    let restored = service
        .finance_restore(
            scope,
            NOW + 12,
            PlanningFinanceRestoreRequest {
                mutation_id: "restore-expense-in-archived-plan".into(),
                kind: PlanningFinanceEntityKind::Record,
                precondition: precondition(
                    "planning.finance.record",
                    &cancelled_record.record_id,
                    cancelled_record.revision,
                ),
            },
        )
        .expect("historical expense restoration is not blocked by archived plan");
    assert!(
        restored
            .receipt
            .record
            .expect("restored expense")
            .archived_at_unix_ms
            .is_none()
    );
    assert!(
        get_task(service, scope, &task.item_id)
            .archived_at_unix_ms
            .is_some()
    );
    let purchase = restored.receipt.purchase.expect("still archived purchase");
    let restored_plan = service
        .finance_restore(
            scope,
            NOW + 13,
            PlanningFinanceRestoreRequest {
                mutation_id: "restore-plan-with-restored-expense".into(),
                kind: PlanningFinanceEntityKind::Purchase,
                precondition: precondition(
                    "planning.finance.purchase",
                    &purchase.purchase_id,
                    purchase.revision,
                ),
            },
        )
        .expect("restoring plan reconciles dedicated task with actual expense");
    assert_eq!(
        restored_plan
            .receipt
            .task_effect
            .expect("task matches settled plan")
            .kind,
        PlanningFinanceTaskEffectKind::Completed
    );
    assert_eq!(
        get_task(service, scope, &task.item_id).task_status,
        Some(PlanningTaskStatus::Completed)
    );
    assert!(
        get_task(service, scope, &task.item_id)
            .archived_at_unix_ms
            .is_none()
    );

    let budget = service
        .finance_budget_create(
            scope,
            NOW,
            PlanningBudgetCreateRequest {
                mutation_id: "budget-archive-lifecycle".into(),
                title: "Yen budget".into(),
                period_start_date: "2026-10-01".into(),
                period_end_date: "2026-11-01".into(),
                limit: money("JPY", "20"),
                category: None,
            },
        )
        .expect("budget lifecycle")
        .receipt
        .budget
        .expect("budget");
    let archive = service
        .finance_archive(
            scope,
            NOW + 1,
            PlanningFinanceArchiveRequest {
                mutation_id: "archive-budget".into(),
                kind: PlanningFinanceEntityKind::Budget,
                precondition: precondition(
                    "planning.finance.budget",
                    &budget.budget_id,
                    budget.revision,
                ),
            },
        )
        .expect("archive budget")
        .receipt
        .budget
        .expect("archived budget");
    let active = service
        .finance_budgets_list(
            scope,
            PlanningBudgetsListRequest {
                range: range(),
                page: page(100),
                archive: PlanningArchiveFilter::Active,
            },
        )
        .expect("active budgets");
    assert!(
        active
            .budgets
            .iter()
            .all(|value| value.budget.budget_id != archive.budget_id)
    );
    service
        .finance_restore(
            scope,
            NOW + 2,
            PlanningFinanceRestoreRequest {
                mutation_id: "restore-budget".into(),
                kind: PlanningFinanceEntityKind::Budget,
                precondition: precondition(
                    "planning.finance.budget",
                    &archive.budget_id,
                    archive.revision,
                ),
            },
        )
        .expect("restore budget");
    match service
        .finance_get(
            scope,
            PlanningFinanceGetRequest {
                kind: PlanningFinanceEntityKind::Budget,
                entity_id: budget.budget_id,
            },
        )
        .expect("restored budget detail")
        .entity
    {
        PlanningFinanceEntity::Budget(value) => {
            assert_eq!(value.expense, "12");
            assert_eq!(value.remaining, "8");
        }
        _ => panic!("budget"),
    }
}

fn assert_two_connection_replay(one: Client, two: Client, scope: &PlanningScope) {
    let scope = scope.clone();
    let barrier = Arc::new(Barrier::new(2));
    let request = record_request("concurrent-record", "1.23", Some("CNY"));
    let results = std::thread::scope(|threads| {
        let scope_one = scope.clone();
        let request_one = request.clone();
        let barrier_one = Arc::clone(&barrier);
        let first = threads.spawn(move || {
            let service = PostgresPlanningService::new(one);
            barrier_one.wait();
            service
                .finance_record_create(&scope_one, NOW, request_one)
                .expect("first concurrent")
        });
        let second = threads.spawn(move || {
            let service = PostgresPlanningService::new(two);
            barrier.wait();
            service
                .finance_record_create(&scope, NOW, request)
                .expect("second concurrent")
        });
        (
            first.join().expect("first thread"),
            second.join().expect("second thread"),
        )
    });
    assert_ne!(results.0.replayed, results.1.replayed);
    assert_eq!(results.0.receipt, results.1.receipt);
}
