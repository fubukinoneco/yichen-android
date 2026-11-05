use std::collections::{BTreeMap, BTreeSet};

use serde::{Deserialize, Serialize};
use serde_json::Value;
use yichen_contracts::{PlanningOperationGetRequest, PlanningTaskCreateRequest};

use crate::{PlanningError, decode, encode};

const MAX_NODES: usize = 5000;
const MAX_PAYLOAD_BYTES: usize = 2 * 1024 * 1024 - 512;

#[derive(Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
struct TreeRequest {
    mutation_id: String,
    parent_task_id: Option<String>,
    expected_parent_revision: Option<u64>,
    nodes: Vec<Node>,
}

#[derive(Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
struct Node {
    key: String,
    parent_key: Option<String>,
    title: String,
    body: String,
    notes: String,
    task_date: Option<String>,
}

fn identifier(value: &str, field: &'static str) -> Result<(), PlanningError> {
    if value.is_empty() || value.len() > 128 || value.contains('\0') {
        return Err(PlanningError::invalid(field));
    }
    Ok(())
}

fn exact_fields(value: &Value, fields: &[&str]) -> Result<(), PlanningError> {
    let object = value.as_object().ok_or_else(|| PlanningError::invalid("payload"))?;
    if object.len() != fields.len() || fields.iter().any(|field| !object.contains_key(*field)) {
        return Err(PlanningError::invalid("payload"));
    }
    Ok(())
}

pub(crate) fn normalize(payload: Value) -> Result<Value, PlanningError> {
    if serde_json::to_vec(&payload).map_err(|_| PlanningError::invalid("payload"))?.len() > MAX_PAYLOAD_BYTES {
        return Err(PlanningError::invalid("payload.maximum_bytes"));
    }
    exact_fields(&payload, &["mutation_id", "parent_task_id", "expected_parent_revision", "nodes"])?;
    let mut request: TreeRequest = decode(payload.clone())?;
    PlanningOperationGetRequest { mutation_id: request.mutation_id.clone() }.validate()?;
    match (&request.parent_task_id, request.expected_parent_revision) {
        (None, None) => (),
        (Some(parent), Some(revision)) if revision > 0 && revision <= i64::MAX as u64 => identifier(parent, "parent_task_id")?,
        _ => return Err(PlanningError::invalid("expected_parent_revision")),
    }
    if request.nodes.is_empty() || request.nodes.len() > MAX_NODES {
        return Err(PlanningError::invalid("nodes.maximum_items"));
    }
    let mut keys = BTreeSet::new();
    let mut children: BTreeMap<&str, Vec<&str>> = BTreeMap::new();
    let mut root = None;
    for (index, node) in request.nodes.iter().enumerate() {
        exact_fields(&payload["nodes"][index], &["key", "parent_key", "title", "body", "notes", "task_date"])?;
        identifier(&node.key, "nodes.key")?;
        if !keys.insert(node.key.as_str()) { return Err(PlanningError::invalid("nodes.key")); }
        if let Some(parent) = &node.parent_key {
            identifier(parent, "nodes.parent_key")?;
            children.entry(parent).or_default().push(&node.key);
        } else if root.replace(node.key.as_str()).is_some() {
            return Err(PlanningError::invalid("nodes.root"));
        }
        let single = PlanningTaskCreateRequest {
            mutation_id: request.mutation_id.clone(), title: node.title.clone(),
            body: node.body.clone(), notes: node.notes.clone(), parent_task_id: None,
            task_date: node.task_date.clone(),
        };
        single.validate()?;
        if let Some(date) = &single.task_date { crate::calendar::date(date, "task_date")?; }
    }
    if children.keys().any(|key| !keys.contains(key)) { return Err(PlanningError::invalid("nodes.parent_key")); }
    let mut visited = BTreeSet::new();
    let mut positions = BTreeMap::new();
    let mut stack = vec![root.ok_or_else(|| PlanningError::invalid("nodes.root"))?];
    while let Some(key) = stack.pop() {
        if !visited.insert(key) { return Err(PlanningError::invalid("nodes.cycle")); }
        positions.insert(key.to_owned(), positions.len());
        if let Some(children) = children.get(key) { stack.extend(children.iter().rev().copied()); }
    }
    if visited.len() != request.nodes.len() { return Err(PlanningError::invalid("nodes.connected")); }
    // Canonical topology retains each sibling's declared order for durable display ordering.
    request.nodes.sort_by_key(|node| positions[&node.key]);
    encode(request)
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    fn request() -> Value {
        json!({"mutation_id":"tree", "parent_task_id":null, "expected_parent_revision":null,
            "nodes":[{"key":"child","parent_key":"root","title":"Child","body":"full body","notes":"","task_date":null},
                     {"key":"root","parent_key":null,"title":"Root","body":"","notes":"","task_date":"2026-10-15"}]})
    }

    #[test]
    fn arbitrary_order_is_canonical_and_invalid_graphs_fail_before_write() {
        let input = request();
        let normalized = normalize(input.clone()).expect("connected tree");
        let mut reordered = input.clone();
        reordered["nodes"].as_array_mut().expect("array").reverse();
        assert_eq!(normalized, normalize(reordered).expect("same tree"));
        for bad in [json!("missing"), json!("child")] {
            let mut input = input.clone(); input["nodes"][0]["parent_key"] = bad;
            assert!(normalize(input).is_err());
        }
        let mut unknown = input.clone(); unknown["nodes"][0]["task_status"] = json!("completed");
        assert!(normalize(unknown).is_err());
        let mut invalid_date = input; invalid_date["nodes"][0]["task_date"] = json!("2026-02-30");
        assert!(normalize(invalid_date).is_err());
    }
}
