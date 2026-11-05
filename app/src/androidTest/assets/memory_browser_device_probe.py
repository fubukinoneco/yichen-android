"""Test APK only: bounded read-only production queries on the registered install."""
import json


def run():
    import android_bridge as bridge

    host = bridge._ensure_formal_host()
    host.ensure_business()  # Explicit lazy installation is outside the read-only sample.
    owner = bridge._owner
    database = host.database
    with database.lock:
        before = database._connection.total_changes
    rows = []
    for dataset in (
        "formal_memory", "formal_memory_dialogue", "event_records", "cognition_records",
        "temporary_knowledge", "relationship_records", "social_organizations",
        "weekly_journals", "monthly_journals", "yearly_journals",
    ):
        query = {"dataset": dataset, "limit": 10, "offset": 0, "max_output_bytes": 40960}
        result = json.loads(bridge.component_invoke("memory_browser", "business_query", json.dumps(query)))
        assert "_host_error" not in result, dataset
        assert result["page_complete"] is True and result["total"] >= len(result["records"])
        row = {"dataset": dataset, "total": result["total"], "page_size": len(result["records"])}
        if result["records"]:
            record = result["records"][0]
            detail = {"dataset": record.get("read_dataset", dataset), "record_id": record["record_id"],
                      "modified_at": record["modified_at"], "byte_offset": 0, "max_output_bytes": 32768}
            value = json.loads(bridge.component_invoke("memory_browser", "business_get", json.dumps(detail)))
            assert "_host_error" not in value, dataset
            assert value["record_id"] == record["record_id"] and value["modified_at"] == record["modified_at"]
            assert value["byte_offset"] == 0 and value["chunk_bytes"] == len(value["chunk_text"].encode("utf-8"))
            row["first_chunk_read"] = True
            row["total_bytes"] = value["total_bytes"]
            row["has_more_chunks"] = value["next_offset"] is not None
            if dataset.startswith("formal_memory") and value["next_offset"] is None:
                material = json.loads(value["chunk_text"])
                assert {"canonical_memory_id", "zone_schema_version", "path", "memory_type", "source_identity",
                        "body_parts", "relations", "memory_status", "final_standard_information"} <= material.keys()
                row["seven_zones_and_original_present"] = True
        rows.append(row)
    with database.lock:
        assert database._connection.total_changes == before
    assert bridge._owner is owner
    return json.dumps({"datasets": rows, "read_sample_database_changes": 0,
                       "model_owner_unchanged": True, "scope": "registered_install_read_only_after_lazy_install"})
