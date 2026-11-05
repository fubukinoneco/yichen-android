use std::collections::BTreeMap;

use postgres::Transaction;
use yichen_contracts::{PlanningItem, PlanningItemKind, PlanningTaskProgress, PlanningTaskStatus,
    PlanningTaskTreeGetRequest, PlanningTaskTreeGetResult};

use crate::store::{PlanningScope, field, integrity, nonnegative, storage};
use crate::{PlanningError, PlanningErrorKind};

// Root traversal visits each node once. Leaf contributions travel upwards; parents never
// contribute their own completion, including when all their children are archived.
pub(crate) const TASK_TREE_CTES: &str = "
WITH RECURSIVE task_nodes AS (
    SELECT i.item_id AS task_id, i.parent_task_id, i.task_status,
        i.archived_at_unix_ms, i.completed_at_unix_ms, i.created_at_unix_ms,
        EXISTS (SELECT 1 FROM yichen_planning.items c
            WHERE c.scope_id=i.scope_id AND c.parent_task_id=i.item_id) AS has_children
    FROM yichen_planning.items i WHERE i.scope_id=$1 AND i.kind='task'
), task_tree AS (
    SELECT n.*, n.archived_at_unix_ms IS NOT NULL AS effectively_archived
    FROM task_nodes n WHERE n.parent_task_id IS NULL
    UNION ALL
    SELECT n.*, p.effectively_archived OR n.archived_at_unix_ms IS NOT NULL
    FROM task_nodes n JOIN task_tree p ON n.parent_task_id=p.task_id
), leaf_contributions AS (
    SELECT t.task_id, t.parent_task_id, 1::bigint AS total,
        (t.task_status='completed')::integer::bigint AS completed,
        t.completed_at_unix_ms AS last_completion
    FROM task_tree t WHERE NOT t.effectively_archived AND NOT t.has_children
    UNION ALL
    SELECT p.task_id, p.parent_task_id, c.total, c.completed, c.last_completion
    FROM leaf_contributions c JOIN task_tree p ON c.parent_task_id=p.task_id
    WHERE NOT p.effectively_archived
), leaf_totals AS (
    SELECT task_id, SUM(total)::bigint AS total_leaf_tasks,
        SUM(completed)::bigint AS completed_leaf_tasks, MAX(last_completion) AS last_completion
    FROM leaf_contributions GROUP BY task_id
), tree_integrity AS (
    SELECT NOT EXISTS (SELECT 1 FROM task_nodes n
        WHERE NOT EXISTS (SELECT 1 FROM task_tree t WHERE t.task_id=n.task_id)) AS tree_valid
), task_projection AS (
    SELECT t.task_id, t.has_children AS task_has_children, t.effectively_archived,
        COALESCE(l.total_leaf_tasks,0)::bigint AS total_leaf_tasks,
        COALESCE(l.completed_leaf_tasks,0)::bigint AS completed_leaf_tasks,
        CASE WHEN NOT t.has_children THEN t.task_status
            WHEN COALESCE(l.total_leaf_tasks,0)>0 AND l.total_leaf_tasks=l.completed_leaf_tasks THEN 'completed'
            WHEN COALESCE(l.completed_leaf_tasks,0)>0 THEN 'in_progress'
            ELSE 'todo' END AS derived_task_status,
        CASE WHEN NOT t.has_children THEN COALESCE(c.completed_since_unix_ms,t.completed_at_unix_ms)
            WHEN COALESCE(l.total_leaf_tasks,0)>0 AND l.total_leaf_tasks=l.completed_leaf_tasks
                THEN COALESCE(c.completed_since_unix_ms,GREATEST(t.created_at_unix_ms,l.last_completion))
            ELSE NULL END AS derived_completed_at_unix_ms
    FROM task_tree t LEFT JOIN leaf_totals l ON l.task_id=t.task_id
    LEFT JOIN yichen_planning.task_completion_state c ON c.scope_id=$1 AND c.task_id=t.task_id
)
";

pub(crate) struct TaskProjection {
    pub progress: PlanningTaskProgress,
    pub has_children: bool,
    pub effectively_archived: bool,
    pub status: PlanningTaskStatus,
    pub completed_at: Option<u64>,
}

pub(crate) fn task_projections(
    tx: &mut Transaction<'_>,
    scope: &PlanningScope,
    ids: &[String],
) -> Result<BTreeMap<String, TaskProjection>, PlanningError> {
    if ids.is_empty() {
        return Ok(BTreeMap::new());
    }
    let rows = tx
        .query(
            &format!(
                "{TASK_TREE_CTES}
        SELECT p.*, v.tree_valid FROM task_projection p CROSS JOIN tree_integrity v
        WHERE p.task_id=ANY($2::text[])"
            ),
            &[&scope.workspace_id(), &ids],
        )
        .map_err(storage)?;
    let mut result = BTreeMap::new();
    for row in rows {
        if !field::<bool>(&row, "tree_valid")? {
            return Err(integrity());
        }
        let task_id: String = field(&row, "task_id")?;
        let total_leaf_tasks = nonnegative(field(&row, "total_leaf_tasks")?)?;
        let completed_leaf_tasks = nonnegative(field(&row, "completed_leaf_tasks")?)?;
        if completed_leaf_tasks > total_leaf_tasks {
            return Err(integrity());
        }
        let status = match field::<String>(&row, "derived_task_status")?.as_str() {
            "todo" => PlanningTaskStatus::Todo,
            "in_progress" => PlanningTaskStatus::InProgress,
            "completed" => PlanningTaskStatus::Completed,
            _ => return Err(integrity()),
        };
        result.insert(
            task_id.clone(),
            TaskProjection {
                progress: PlanningTaskProgress {
                    task_id,
                    total_leaf_tasks,
                    completed_leaf_tasks,
                },
                has_children: field(&row, "task_has_children")?,
                effectively_archived: field(&row, "effectively_archived")?,
                status,
                completed_at: field::<Option<i64>>(&row, "derived_completed_at_unix_ms")?
                    .map(crate::store::positive)
                    .transpose()?,
            },
        );
    }
    if result.len() != ids.len() {
        return Err(integrity());
    }
    Ok(result)
}

pub(crate) fn decorate_items(
    tx: &mut Transaction<'_>,
    scope: &PlanningScope,
    items: &mut [PlanningItem],
) -> Result<Vec<PlanningTaskProgress>, PlanningError> {
    let ids = items
        .iter()
        .filter(|item| item.kind == PlanningItemKind::Task)
        .map(|item| item.item_id.clone())
        .collect::<Vec<_>>();
    let projections = task_projections(tx, scope, &ids)?;
    let mut progress = Vec::with_capacity(ids.len());
    for item in items {
        if item.kind != PlanningItemKind::Task {
            continue;
        }
        let value = projections.get(&item.item_id).ok_or_else(integrity)?;
        item.task_has_children = value.has_children;
        item.effectively_archived = value.effectively_archived;
        item.task_status = Some(value.status);
        item.completed_at_unix_ms = value.completed_at;
        progress.push(value.progress.clone());
    }
    Ok(progress)
}

pub(crate) fn set_task_flags(
    tx: &mut Transaction<'_>,
    scope: &PlanningScope,
    item: &mut PlanningItem,
) -> Result<(), PlanningError> {
    if item.kind != PlanningItemKind::Task {
        return Ok(());
    }
    let values = task_projections(tx, scope, std::slice::from_ref(&item.item_id))?;
    let value = values.get(&item.item_id).ok_or_else(integrity)?;
    item.task_has_children = value.has_children;
    item.effectively_archived = value.effectively_archived;
    Ok(())
}

pub(crate) fn validate_task_write(
    tx: &mut Transaction<'_>,
    scope: &PlanningScope,
    next: &PlanningItem,
    current: Option<&PlanningItem>,
) -> Result<(), PlanningError> {
    if next.kind != PlanningItemKind::Task {
        return Ok(());
    }
    if let Some(current) = current {
        let mut flags = current.clone();
        set_task_flags(tx, scope, &mut flags)?;
        if flags.task_has_children
            && (next.task_status != current.task_status
                || next.completed_at_unix_ms != current.completed_at_unix_ms)
        {
            return Err(PlanningError::new(PlanningErrorKind::StateConflict));
        }
        let restoring = current.archived_at_unix_ms.is_some() && next.archived_at_unix_ms.is_none();
        if flags.effectively_archived && !restoring {
            return Err(PlanningError::new(PlanningErrorKind::ItemArchived));
        }
    }
    let Some(parent_id) = &next.parent_task_id else {
        return Ok(());
    };
    if parent_id == &next.item_id {
        return Err(PlanningError::invalid("parent_task_id"));
    }
    let parent = tx
        .query_opt(
            "SELECT kind FROM yichen_planning.items WHERE scope_id=$1 AND item_id=$2",
            &[&scope.workspace_id(), parent_id],
        )
        .map_err(storage)?
        .ok_or_else(|| PlanningError::new(PlanningErrorKind::ReferenceNotFound))?;
    if field::<String>(&parent, "kind")? != "task" {
        return Err(PlanningError::new(PlanningErrorKind::ReferenceNotFound));
    }
    let row = tx.query_one("WITH RECURSIVE ancestors AS (
        SELECT item_id,parent_task_id,archived_at_unix_ms,ARRAY[item_id] AS path,false AS cycle
        FROM yichen_planning.items WHERE scope_id=$1 AND item_id=$2
        UNION ALL
        SELECT p.item_id,p.parent_task_id,p.archived_at_unix_ms,a.path||p.item_id,p.item_id=ANY(a.path)
        FROM ancestors a JOIN yichen_planning.items p ON p.scope_id=$1 AND p.item_id=a.parent_task_id
        WHERE NOT a.cycle
    ) SELECT COALESCE(bool_or(cycle OR item_id=$3),false) AS invalid_cycle,
        COALESCE(bool_or(archived_at_unix_ms IS NOT NULL),false) AS archived FROM ancestors",
        &[&scope.workspace_id(), parent_id, &next.item_id]).map_err(storage)?;
    if field::<bool>(&row, "invalid_cycle")? {
        return Err(PlanningError::invalid("parent_task_id"));
    }
    if field::<bool>(&row, "archived")? {
        return Err(PlanningError::new(PlanningErrorKind::ReferenceArchived));
    }
    Ok(())
}

pub(crate) fn synchronize_completion_state(
    tx: &mut Transaction<'_>,
    scope: &PlanningScope,
    now: u64,
) -> Result<(), PlanningError> {
    let now = crate::store::signed(now)?;
    // Include identities and topology, not editable text or deadlines, in the continuity fact.
    tx.execute(&format!("{TASK_TREE_CTES}, clock_members AS (
        SELECT t.task_id AS ancestor_id,t.parent_task_id AS ancestor_parent,
            t.task_id,t.parent_task_id,t.has_children,t.task_status,t.completed_at_unix_ms
        FROM task_tree t WHERE NOT t.effectively_archived
        UNION ALL
        SELECT p.task_id,p.parent_task_id,m.task_id,m.parent_task_id,m.has_children,
            m.task_status,m.completed_at_unix_ms
        FROM clock_members m JOIN task_tree p ON p.task_id=m.ancestor_parent
        WHERE NOT p.effectively_archived
    ), fingerprints AS (
        SELECT ancestor_id,md5(string_agg(task_id || ':' || COALESCE(parent_task_id,'') ||
            ':' || has_children::text || ':' || task_status || ':' ||
            COALESCE(completed_at_unix_ms,0)::text,',' ORDER BY task_id)) AS fingerprint
        FROM clock_members GROUP BY ancestor_id
    )
    INSERT INTO yichen_planning.task_completion_state(scope_id,task_id,fingerprint,completed_since_unix_ms)
        SELECT $1,p.task_id,COALESCE(f.fingerprint,'archived'),
            CASE WHEN NOT p.effectively_archived AND p.total_leaf_tasks>0
                AND p.total_leaf_tasks=p.completed_leaf_tasks
                THEN GREATEST($2,n.created_at_unix_ms) ELSE NULL END
        FROM task_projection p JOIN task_nodes n ON n.task_id=p.task_id
        LEFT JOIN fingerprints f ON f.ancestor_id=p.task_id
        WHERE true
    ON CONFLICT(scope_id,task_id) DO UPDATE SET
        completed_since_unix_ms=CASE
            WHEN EXCLUDED.completed_since_unix_ms IS NULL THEN NULL
            WHEN yichen_planning.task_completion_state.fingerprint=EXCLUDED.fingerprint
                AND yichen_planning.task_completion_state.completed_since_unix_ms IS NOT NULL
                THEN yichen_planning.task_completion_state.completed_since_unix_ms
            ELSE EXCLUDED.completed_since_unix_ms END,
        fingerprint=EXCLUDED.fingerprint"), &[&scope.workspace_id(),&now]).map_err(storage)?;
    Ok(())
}

impl crate::PostgresPlanningService {
    pub fn task_tree_get(
        &self,
        scope: &PlanningScope,
        request: PlanningTaskTreeGetRequest,
    ) -> Result<PlanningTaskTreeGetResult, PlanningError> {
        request.validate()?;
        let mut client = self.client()?;
        let mut tx = crate::store::read_transaction(&mut client)?;
        let cursor = crate::store::change_cursor(&mut tx, scope)?;
        let root = tx.query_opt("WITH RECURSIVE ancestors AS (
            SELECT item_id,parent_task_id,ARRAY[item_id] AS path FROM yichen_planning.items
            WHERE scope_id=$1 AND item_id=$2 AND kind='task'
            UNION ALL SELECT p.item_id,p.parent_task_id,a.path||p.item_id
            FROM ancestors a JOIN yichen_planning.items p ON p.scope_id=$1 AND p.item_id=a.parent_task_id
            WHERE NOT p.item_id=ANY(a.path)
        ) SELECT item_id FROM ancestors WHERE parent_task_id IS NULL",
            &[&scope.workspace_id(),&request.task_id]).map_err(storage)?
            .ok_or_else(|| PlanningError::new(PlanningErrorKind::NotFound))?;
        let root_task_id: String = field(&root,"item_id")?;
        let rows=tx.query("WITH RECURSIVE branch AS (
            SELECT i.*,ARRAY[i.item_id] AS path FROM yichen_planning.items i
            WHERE scope_id=$1 AND item_id=$2
            UNION ALL SELECT c.*,p.path||c.item_id FROM yichen_planning.items c
            JOIN branch p ON p.item_id=c.parent_task_id WHERE c.scope_id=$1 AND NOT c.item_id=ANY(p.path)
        ) SELECT * FROM branch ORDER BY path LIMIT 5001",
            &[&scope.workspace_id(),&root_task_id]).map_err(storage)?;
        if rows.len()>5000 { return Err(PlanningError::invalid("task_tree.maximum_items")); }
        let mut items = rows.iter().map(crate::store::row_item).collect::<Result<Vec<_>,_>>()?;
        let task_progress = decorate_items(&mut tx,scope,&mut items)?;
        tx.commit().map_err(storage)?;
        Ok(PlanningTaskTreeGetResult { root_task_id,items,task_progress,change_cursor:cursor })
    }
}

