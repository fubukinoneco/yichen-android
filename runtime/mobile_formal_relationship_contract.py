"""Scoped PID selectors for existing people, independent of channel accounts."""
from __future__ import annotations

from collections.abc import Mapping
import copy
import re

from core.beichen_hub.xingshi_graph import formal_analysis as original


NEW_PERSON_ALIAS_PATTERN = r"^N[0-9a-f]{32}$"


def staged_new_people(state):
    rows = (state.get("staged") or {}).get("relationships") or {}
    return {key: item for key, item in rows.items() if isinstance(item, Mapping)
        and isinstance(key, str) and re.fullmatch(NEW_PERSON_ALIAS_PATTERN, key)
        and item.get("candidate_id") == key and item.get("expected_revision") is None
        and item.get("person_id") is None and item.get("channel_identity_index") == {}}


def relationship_subjects(provider, state, reading_view):
    subjects = provider._relationship_subjects(reading_view)
    for alias, item in staged_new_people(state).items():
        subjects[alias] = {"candidate_id": alias, "person_id": None, "expected_revision": None,
            "channel_identity_index": {}, "current_channel_identity_index": {}, "channel_identity_aliases": {},
            "channel_identities": {}, "relationship_writable": True,
            "names": set(value for value in item["objective_identity_attributes"].values() if value.strip())}
    return subjects


def staged_new_people_rows(state):
    return [{"subject_alias": alias, "existing_person": False, "can_stage_relationship": True,
        "channel_identities": [], "names": sorted(set(item["objective_identity_attributes"].values())),
        "current_values": original._model_visible_formal_value(dict(item))}
        for alias, item in sorted(staged_new_people(state).items())]


def freeze_relationship_subjects(value):
    if not isinstance(value, dict) or set(value) != {"subjects"} or not isinstance(value["subjects"], list):
        raise ValueError("xingshi.formal.relationship_subjects_invalid")
    subjects = value["subjects"]
    if len(subjects) > 10000 or any(not isinstance(item, dict) for item in subjects):
        raise ValueError("xingshi.formal.relationship_subjects_invalid")
    subjects = sorted(subjects, key=lambda item: str(item.get("sort_key", "")))
    unlinked = [item for item in subjects if item.get("channel_identity_index") == {}
        and item.get("person_id") is not None]
    if not unlinked:
        return original._freeze_relationship_subjects(value)
    fields = {"sort_key", "candidate_id", "person_id", "revision", "channel_identity_index",
        "current_channel_identity_index", "names", "current_values"}
    for item in unlinked:
        if (set(item) != fields or not isinstance(item["candidate_id"], str) or not item["candidate_id"]
                or not isinstance(item["person_id"], str) or not item["person_id"]
                or type(item["revision"]) is not int or item["revision"] < 1
                or item["current_channel_identity_index"] != {}
                or not isinstance(item["names"], list)
                or any(not isinstance(name, str) or not name for name in item["names"])
                or not isinstance(item["current_values"], dict)):
            raise ValueError("xingshi.formal.relationship_subjects_invalid")
        if "channel_identities" in item["current_values"]:
            details = item["current_values"]["channel_identities"]
            if not isinstance(details, dict):
                raise ValueError("xingshi.formal.relationship_subjects_invalid")
            original.validate_channel_identity_groups({key: original.ChannelIdentityDetails.model_validate(group)
                for key, group in details.items()}, {})
    unlinked_ids = {id(item) for item in unlinked}
    linked = [item for item in subjects if id(item) not in unlinked_ids]
    legacy_rows, legacy_bindings = original._freeze_relationship_subjects({"subjects": linked})
    remaining = iter(legacy_rows)
    visible, bindings = [], {}
    for ordinal, item in enumerate(subjects, 1):
        alias = f"P{ordinal:06d}"
        if id(item) in unlinked_ids:
            row = {"subject_alias": alias, "names": sorted(set(item["names"])), "channel_identities": [],
                "existing_person": True, "can_stage_relationship": True,
                "current_values": original._model_visible_formal_value(item["current_values"])}
            binding = {"candidate_id": item["candidate_id"], "person_id": item["person_id"],
                "expected_revision": item["revision"], "channel_identity_index": {},
                "current_channel_identity_index": {}, "channel_identity_aliases": {}, "channel_identities": {}}
        else:
            row = next(remaining)
            binding = legacy_bindings[row["subject_alias"]]
            row["subject_alias"] = alias
        visible.append(row)
        bindings[alias] = binding
    return visible, bindings


def membership_key(item):
    person = item.get("target_person_id")
    if person is not None:
        return str(item["organization_id"]), "person", str(person)
    if item.get("target_candidate_id") is not None:
        return str(item["organization_id"]), "candidate", str(item["target_candidate_id"])
    identity = item["person_channel_identity"]
    return str(item["organization_id"]), str(identity["key"]), str(identity["value"])


def membership_state_for_proposal(provider, state, reading_view):
    """Keep a selected person when this same draft removes its selected account."""
    result = None
    staged = state["staged"]
    relationships = {item.get("person_id"): item for item in staged["relationships"].values()
        if item.get("person_id") is not None}
    subjects = provider._relationship_subjects(reading_view)
    for key, member in staged["organization_memberships"].items():
        identity = member.get("person_channel_identity")
        if not isinstance(identity, Mapping):
            continue
        selected = [subject for subject in subjects.values() if subject.get("person_id") is not None
            and subject.get("current_channel_identity_index", {}).get(identity["key"]) == identity["value"]]
        if len(selected) != 1:
            continue
        subject = selected[0]
        patches = relationships.get(subject["person_id"], {}).get("channel_identity_patches") or []
        if not any(patch["operation"] == "remove" and patch["channel_identity"] == identity for patch in patches):
            continue
        if result is None:
            result = copy.deepcopy(state)
        updated = result["staged"]["organization_memberships"][key]
        updated.pop("person_channel_identity")
        updated.update(target_person_id=subject["person_id"], expected_person_revision=subject["expected_revision"])
    return state if result is None else result


def validate_membership_dependencies(provider, state, reading_view):
    staged = state.get("staged")
    if not isinstance(staged, Mapping) or not isinstance(staged.get("organization_memberships"), Mapping):
        raise ValueError("xingshi.formal.task_state_invalid")
    candidates = staged_new_people(state)
    for relationship in (staged.get("relationships") or {}).values():
        for patch in relationship.get("person_relationship_patches") or []:
            if patch.get("target_candidate_id") is not None and patch["target_candidate_id"] not in candidates:
                raise ValueError("xingshi.formal.relationship_candidate_missing")
    memberships = staged["organization_memberships"]
    if not memberships:
        return
    organizations = {str(row["organization_id"]) for row in
        (reading_view.get("formal_table_views") or {}).get("organizations", [])
        if isinstance(row, Mapping) and row.get("organization_id")}
    organizations.update(str(row["organization_id"]) for row in (staged.get("organizations") or {}).values()
        if isinstance(row, Mapping) and row.get("organization_id"))
    subjects = relationship_subjects(provider, state, reading_view)
    people, channels = set(), set()
    for subject in subjects.values():
        if subject.get("person_id") is not None:
            people.add((subject["person_id"], subject.get("expected_revision")))
        try:
            channels.add(provider._membership_identity(subject, state))
        except ValueError as error:
            if str(error) != "xingshi.formal.membership_person_requires_relationship":
                raise
    for item in memberships.values():
        if not isinstance(item, Mapping):
            raise ValueError("xingshi.formal.task_state_invalid")
        if str(item.get("organization_id")) not in organizations:
            raise ValueError("xingshi.formal.membership_organization_unknown")
        if item.get("target_candidate_id") is not None:
            if item["target_candidate_id"] not in candidates or item.get("person_channel_identity") is not None or item.get("target_person_id") is not None:
                raise ValueError("xingshi.formal.relationship_candidate_missing")
        elif item.get("target_person_id") is not None:
            if item.get("person_channel_identity") is not None or (
                    item["target_person_id"], item.get("expected_person_revision")) not in people:
                raise ValueError("xingshi.formal.membership_person_requires_relationship")
        else:
            identity = item.get("person_channel_identity")
            if not isinstance(identity, Mapping) or (str(identity.get("key")), str(identity.get("value"))) not in channels:
                raise ValueError("xingshi.formal.membership_person_requires_relationship")


def relationship_target_key(item):
    if item.get("target_person_id") is not None:
        return "person", item["target_person_id"], ""
    if item.get("target_candidate_id") is not None:
        return "candidate", item["target_candidate_id"], ""
    identity = item["target_channel_identity"]
    return "channel", identity["key"], identity["value"]


def normalize_relationship_patches(provider, subject, subjects, patches):
    if not isinstance(patches, list) or not patches:
        raise ValueError("xingshi.formal.relationship_patch_invalid")
    known = set()
    for target in subjects.values():
        if target.get("person_id") is not None:
            known.add(("person", target["person_id"], ""))
        elif re.fullmatch(NEW_PERSON_ALIAS_PATTERN, str(target.get("candidate_id", ""))):
            known.add(("candidate", target["candidate_id"], ""))
        known.update(("channel", key, value) for key, value in target.get("channel_identity_index", {}).items())
    own = {("person", subject["person_id"], "")} if subject.get("person_id") is not None else {
        ("candidate", subject.get("candidate_id"), "")}
    own.update(("channel", key, value) for key, value in subject.get("channel_identity_index", {}).items())
    changed, result = set(), []
    for raw in patches:
        if not isinstance(raw, Mapping) or "target_candidate_id" in raw:
            raise ValueError("xingshi.formal.relationship_patch_invalid")
        patch = dict(raw)
        alias = patch.get("target_subject_alias")
        target = subjects.get(alias) if isinstance(alias, str) else None
        if target is not None and re.fullmatch(NEW_PERSON_ALIAS_PATTERN, str(target.get("candidate_id", ""))):
            if any(key in patch for key in ("target_person_id", "target_channel_identity")):
                raise ValueError("xingshi.formal.relationship_patch_invalid")
            patch.pop("target_subject_alias")
            patch["target_candidate_id"] = target["candidate_id"]
        else:
            patch, _ = provider._resolve_relationship_target(patch, subjects)
        key = relationship_target_key(patch)
        operation = patch.get("operation")
        if operation not in {"upsert", "remove"} or key not in known or key in own or key in changed:
            raise ValueError("xingshi.formal.relationship_patch_invalid")
        changed.add(key)
        selector = "target_person_id" if key[0] == "person" else "target_candidate_id" if key[0] == "candidate" else "target_channel_identity"
        expected = {"operation", selector} | ({"relation_labels", "source_refs"} if operation == "upsert" else set())
        if set(patch) != expected:
            raise ValueError("xingshi.formal.relationship_patch_invalid")
        result.append(patch)
    return result


def normalize_channel_patches(subject, subjects, patches):
    if subject.get("person_id") is None or subject.get("expected_revision") is None or not isinstance(patches, list) or not patches:
        raise ValueError("xingshi.formal.relationship_channel_patch_invalid")
    aliases = {alias: dict(channel) for candidate in subjects.values()
        for alias, channel in candidate.get("channel_identity_aliases", {}).items()}
    current = dict(subject.get("current_channel_identity_index") or {})
    changed, result = set(), []
    for patch in patches:
        if not isinstance(patch, Mapping) or set(patch) != {"operation", "channel_alias"}:
            raise ValueError("xingshi.formal.relationship_channel_patch_invalid")
        operation, channel = patch.get("operation"), aliases.get(patch.get("channel_alias"))
        if operation not in {"upsert", "remove"} or channel is None:
            raise ValueError("xingshi.formal.relationship_channel_patch_invalid")
        key, value = channel.get("key"), channel.get("value")
        if not isinstance(key, str) or not key or not isinstance(value, str) or not value or key in changed:
            raise ValueError("xingshi.formal.relationship_channel_patch_invalid")
        changed.add(key)
        if operation == "remove":
            if current.get(key) != value:
                raise ValueError("xingshi.formal.relationship_channel_patch_invalid")
            current.pop(key)
        else:
            if channel.get("attached") and current.get(key) != value:
                raise ValueError("xingshi.formal.relationship_channel_patch_invalid")
            current[key] = value
        result.append({"operation": operation, "channel_identity": {"key": key, "value": value}})
    return result
