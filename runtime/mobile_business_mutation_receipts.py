"""Durable Android business effects; keep accepted classes on disk."""
from __future__ import annotations

import json
import re

from mobile_business_mutation_contract import (
    ACTION_DISPOSITIONS, BUSINESS_MUTATION_ACTIONS, MUTATION_ID_PATTERN,
    PID_PATTERN, REMOVAL_ACTIONS, UPDATE_ACTIONS, business_mutation_output_schema,
)
from jsonschema import Draft202012Validator
from xingshi_business_contracts import identifier
from xingshi_contracts import XingshiIntegrityError, XingshiInvalidRequest
from xingshi_projection import timestamp_millis


TABLE = "business_mutation_receipts"
COMPONENT = "xingshi.formal.business_mutation_receipts"
VERSION = 1
DDL = (
    """CREATE TABLE business_mutation_receipts (
        workspace_id TEXT NOT NULL REFERENCES formal_memory_source_bindings(workspace_id),
        mutation_id TEXT NOT NULL,
        request_sha256 TEXT NOT NULL CHECK(length(request_sha256)=64 AND request_sha256 NOT GLOB '*[^0-9a-f]*'),
        beichen_run_id TEXT NOT NULL,
        before_revision INTEGER CHECK(before_revision>0), result_revision INTEGER CHECK(result_revision>0),
        result_json TEXT NOT NULL CHECK(json_valid(result_json) AND json_type(result_json)='object'),
        created_at_unix_ms INTEGER NOT NULL CHECK(created_at_unix_ms>0),
        PRIMARY KEY(workspace_id,mutation_id))""",
)
_OUTPUT = Draft202012Validator(business_mutation_output_schema())


def project_business_receipt(row):
    """First return, replay, restore validation, and lookup share one projection."""
    try:
        result = json.loads(row["result_json"])
        if not _OUTPUT.is_valid(result):
            raise ValueError()
        dataset, action = result["dataset"], result["action"]
        before, after = row["before_revision"], row["result_revision"]
        identifier(row["beichen_run_id"])
        if (action not in BUSINESS_MUTATION_ACTIONS.get(dataset, ())
                or result["disposition"] != ACTION_DISPOSITIONS[action]
                or result["mutation_id"] != row["mutation_id"]
                or not re.fullmatch(MUTATION_ID_PATTERN, result["mutation_id"])
                or (dataset == "relationship_records") != (result["person_id"] is not None)
                or (result["person_id"] is not None and
                    (not re.fullmatch(PID_PATTERN, result["person_id"])
                     or result["record_id"] != result["person_id"]))
                or (before is None) != (action == "create")
                or (after is None) != (action in REMOVAL_ACTIONS)):
            raise ValueError()
        if after is None:
            if result["modified_at"] is not None:
                raise ValueError()
        elif timestamp_millis(result["modified_at"]) < after:
            raise ValueError()
        if before is not None and after is not None:
            if after < before or (after == before and action not in UPDATE_ACTIONS):
                raise ValueError()
            if after == before:
                result["disposition"] = "unchanged"
        return result
    except (KeyError, TypeError, ValueError, XingshiInvalidRequest) as error:
        raise XingshiIntegrityError("xingshi.business.mutation_receipt_integrity") from error
