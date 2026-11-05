//! Android transaction adapter for the original social settings/core contracts.
use super::*;
use std::collections::BTreeSet;
use yichen_identity::{ExternalCoreAdminCredentialState, GovernanceCredentialError,
    GovernanceCredentialErrorKind, GovernanceVoteDecision as IdentityDecision, SecretInput};

const STRANGER: &str = "PGR_YBDTZ40HBXKQJP8HKRX4YXYQNP";
const NORMAL: &str = "PGR_WVD0EXE06D9D24CDTRYNR2CGSG";
const PERMISSIONS: [&str; 12] = ["group.policy.manage", "group.membership.assign",
    "memory.privileged_maintain", "connector.manage", "restricted_data.access", "automation.manage",
    "workspace.write", "process.control", "external.publish", "thread.cross_control",
    "system.maintenance", "system.settings"];

pub struct SocialPassword(SecretInput);
impl<'de> Deserialize<'de> for SocialPassword {
    fn deserialize<D: serde::Deserializer<'de>>(deserializer: D) -> std::result::Result<Self, D::Error> {
        SecretInput::from_utf8(String::deserialize(deserializer)?).map(Self)
            .map_err(|_| serde::de::Error::custom("invalid password input"))
    }
}

#[derive(Clone, Deserialize, Serialize)]
#[serde(tag = "operation", rename_all = "snake_case", deny_unknown_fields)]
pub enum SocialMutation {
    GroupCreate { display_name: String, soft_prompt_description: String,
        hard_permissions: Vec<String>, expected_governance_revision: u64 },
    GroupUpdate { group_id: String, display_name: String, soft_prompt_description: String,
        hard_permissions: Vec<String>, expected_group_revision: u64, expected_governance_revision: u64 },
    GroupDelete { group_id: String, expected_group_revision: u64, expected_governance_revision: u64 },
    PersonGroupAssign { target_person_id: String, target_group_id: String,
        expected_relationship_revision: u64, expected_governance_revision: u64 },
}

#[derive(Clone, Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
pub struct GroupRecord {
    pub group_id: String,
    pub display_name: String,
    pub soft_prompt_description: String,
    pub hard_permissions: Vec<String>,
    pub group_revision: u64,
    pub builtin_kind: Option<String>,
    pub governance_revision: u64,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Person {
    person_id: String,
    record_id: String,
    permission_group_id: String,
    relationship_revision: u64,
    active_person: bool,
    native_identity_person_id: Option<String>,
}

fn canonical_permissions(values: &[String]) -> Result<Vec<String>> {
    let set: BTreeSet<_> = values.iter().collect();
    if set.len() != values.len() || values.iter().any(|name| !PERMISSIONS.contains(&name.as_str())) {
        return Err(invalid_request());
    }
    Ok(PERMISSIONS.iter().filter(|name| set.iter().any(|value| value.as_str() == **name))
        .map(|name| (*name).to_owned()).collect())
}

fn mutation_value(mutation: &SocialMutation) -> Result<Value> {
    let mut raw = serde_json::to_value(mutation).map_err(|_| invalid_request())?;
    for key in ["display_name", "soft_prompt_description"] {
        if let Some(text) = raw.get(key).and_then(Value::as_str) {
            validate_group_text(text, if key == "display_name" {128} else {1024}, key != "display_name")?;
            raw[key] = Value::String(text.trim().to_owned());
        }
    }
    if let Some(permissions) = raw.get("hard_permissions") {
        let names: Vec<String> = serde_json::from_value(permissions.clone()).map_err(|_| invalid_request())?;
        raw["hard_permissions"] = value(canonical_permissions(&names)?)?;
    }
    for key in ["group_id", "target_group_id"] {
        if let Some(id) = raw.get(key).and_then(Value::as_str) { validate_group_id(id)?; }
    }
    if let Some(id) = raw.get("target_person_id").and_then(Value::as_str) { validate_person_id(id)?; }
    for key in ["expected_governance_revision", "expected_group_revision", "expected_relationship_revision"] {
        if raw.get(key).is_some_and(|revision| revision.as_u64().is_none_or(|revision| revision == 0)) {
            return Err(invalid_request());
        }
    }
    Ok(raw)
}

fn bound_candidate(state: &Snapshot, purpose: &str, binding: Value, prefix: &str) -> Result<Value> {
    let candidate = json!({"schema_version":1,"purpose":purpose,"workspace_id":state.root.workspace_id,
        "actor_person_id":state.actor_account_person_id,"mutation":binding});
    let hash = format!("{:x}", Sha256::digest(serde_json::to_vec(&candidate).map_err(|_| invalid_request())?));
    Ok(json!({"candidate_sha256":hash,"proposal_id":format!("{prefix}{}", &hash[..32])}))
}

pub(super) fn settings_candidate(state: &Snapshot, authority: &Authority<'_>, mutation: &SocialMutation) -> Result<Value> {
    require_actor(state, authority)?;
    bound_candidate(state, "beichen.governance.settings.save", mutation_value(mutation)?, "govsettings:")
}

fn verify_action(state: &Snapshot, authority: &Authority<'_>, receipt: &ReauthReceipt,
    candidate: &Value, purpose: ReauthPurpose) -> Result<()> {
    let actor = require_actor(state, authority)?;
    let host = authority.credentials.ok_or_else(integrity_error)?;
    if receipt.voter_person_id() != actor.person_id || receipt.purpose() != purpose
        || receipt.proposal_id() != candidate["proposal_id"].as_str().ok_or_else(integrity_error)?
        || receipt.proposal_hash() != candidate["candidate_sha256"].as_str().ok_or_else(integrity_error)?
        || receipt.decision() != IdentityDecision::Yes || receipt.credential_revision() != actor.credential_revision
        || receipt.key_id() != host.key_id() {
        return Err(Error::new(Kind::InvalidTransition));
    }
    receipt.verify(&host.public_signing_key(), unix_time_ms()?).map_err(|_| Error::new(Kind::InvalidTransition))
}

fn consume_action<R: Repository>(tx: &mut Transaction<'_, R>, receipt: &ReauthReceipt, candidate: &Value) -> Result<()> {
    tx.write(RepositoryRequest::ConsumeSocialReceipt { receipt_id: receipt.receipt_id(), binding: candidate })
}

fn expected(state: &Snapshot, revision: u64) -> Result<()> {
    if revision == 0 { return Err(invalid_request()); }
    if state.governance_revision != revision { return Err(Error::new(Kind::Conflict)); }
    Ok(())
}

fn group<R: Repository>(tx: &mut Transaction<'_, R>, id: &str) -> Result<GroupRecord> {
    validate_group_id(id)?;
    let group: Option<GroupRecord> = tx.read(RepositoryRequest::SocialGroup { group_id: id })?;
    group.ok_or_else(|| Error::new(Kind::NotFound))
}

fn person<R: Repository>(tx: &mut Transaction<'_, R>, id: &str) -> Result<Person> {
    validate_person_id(id)?;
    let person: Option<Person> = tx.read(RepositoryRequest::SocialPerson { person_id: id })?;
    let person = person.ok_or_else(|| Error::new(Kind::NotFound))?;
    if person.person_id != id || !person.active_person || person.record_id.is_empty()
        || person.relationship_revision == 0 { return Err(Error::new(Kind::InvalidTransition)); }
    Ok(person)
}

pub(super) fn target_native_identity<R: Repository>(tx: &mut Transaction<'_, R>, id: &str) -> Result<String> {
    let identity = person(tx, id)?.native_identity_person_id.ok_or_else(|| Error::new(Kind::InvalidTransition))?;
    validate_identity_person_id(&identity)?;
    Ok(identity)
}

fn protected(state: &Snapshot, person: &str) -> bool {
    person == state.root.person_id || state.members.iter().any(|member| member.person_id == person && member.status == "active")
}

fn permission_subset(actor: &GroupRecord, names: &[String]) -> Result<()> {
    if names.iter().any(|name| name == "memory.privileged_maintain" || !actor.hard_permissions.contains(name)) {
        return Err(Error::new(Kind::InvalidTransition));
    }
    Ok(())
}

fn require_permission(actor: &GroupRecord, name: &str) -> Result<()> {
    if !actor.hard_permissions.iter().any(|value| value == name) { return Err(Error::new(Kind::InvalidTransition)); }
    Ok(())
}

fn new_group_id(receipt: &ReauthReceipt) -> String {
    let digest = Sha256::digest(receipt.receipt_id().as_bytes());
    let mut number = u128::from_be_bytes(digest[..16].try_into().expect("sha256 length"));
    let alphabet = b"0123456789ABCDEFGHJKMNPQRSTVWXYZ";
    let mut digits = [b'0';26];
    for digit in digits.iter_mut().rev() { *digit = alphabet[(number & 31) as usize]; number >>= 5; }
    format!("PGR_{}", String::from_utf8_lossy(&digits))
}

pub(super) fn save<R: Repository>(tx: &mut Transaction<'_, R>, state: &Snapshot, authority: &Authority<'_>,
    mutation: SocialMutation, receipt: &ReauthReceipt) -> Result<Value> {
    let candidate = settings_candidate(state, authority, &mutation)?;
    verify_action(state, authority, receipt, &candidate, ReauthPurpose::BusinessPrivilegedSave)?;
    let actor_person = person(tx, &state.actor_account_person_id)?;
    let actor = group(tx, &actor_person.permission_group_id)?;
    let normalized = mutation_value(&mutation)?;
    expected(state, normalized["expected_governance_revision"].as_u64().ok_or_else(invalid_request)?)?;
    consume_action(tx, receipt, &candidate)?;
    let operation = normalized["operation"].as_str().ok_or_else(invalid_request)?;
    let result = match mutation {
        SocialMutation::GroupCreate { display_name, soft_prompt_description, hard_permissions, .. } => {
            require_permission(&actor, "group.policy.manage")?;
            let permissions = canonical_permissions(&hard_permissions)?;
            permission_subset(&actor, &permissions)?;
            let record = GroupRecord { group_id:new_group_id(receipt), display_name:display_name.trim().to_owned(),
                soft_prompt_description:soft_prompt_description.trim().to_owned(), hard_permissions:permissions,
                group_revision:1,builtin_kind:None,governance_revision:state.governance_revision + 1 };
            tx.write(RepositoryRequest::SaveGroup { group:&record,expected_group_revision:None })?;
            value(record)?
        }
        SocialMutation::GroupUpdate { group_id, display_name, soft_prompt_description, hard_permissions,
            expected_group_revision, .. } => {
            require_permission(&actor, "group.policy.manage")?;
            if group_id == CORE_ADMIN_GROUP_ID || group_id == STRANGER || group_id == actor.group_id {
                return Err(Error::new(Kind::InvalidTransition));
            }
            let old = group(tx, &group_id)?;
            if old.group_revision != expected_group_revision { return Err(Error::new(Kind::Conflict)); }
            let permissions = canonical_permissions(&hard_permissions)?;
            permission_subset(&actor, &permissions)?;
            let record = GroupRecord { group_id,display_name:display_name.trim().to_owned(),
                soft_prompt_description:soft_prompt_description.trim().to_owned(),hard_permissions:permissions,
                group_revision:old.group_revision.checked_add(1).ok_or_else(integrity_error)?,
                builtin_kind:old.builtin_kind,governance_revision:state.governance_revision + 1 };
            tx.write(RepositoryRequest::SaveGroup { group:&record,expected_group_revision:Some(expected_group_revision) })?;
            value(record)?
        }
        SocialMutation::GroupDelete { group_id, expected_group_revision, .. } => {
            require_permission(&actor, "group.policy.manage")?;
            if group_id == CORE_ADMIN_GROUP_ID || group_id == STRANGER || group_id == actor.group_id {
                return Err(Error::new(Kind::InvalidTransition));
            }
            if group(tx, &group_id)?.group_revision != expected_group_revision { return Err(Error::new(Kind::Conflict)); }
            let members: Vec<String> = tx.read(RepositoryRequest::SocialGroupMembers { group_id:&group_id })?;
            if members.iter().any(|id| protected(state,id)) { return Err(integrity_error()); }
            tx.write(RepositoryRequest::DeleteGroup { group_id:&group_id,expected_group_revision })?;
            json!({"group_id":group_id,"deleted":true,"governance_revision":state.governance_revision + 1})
        }
        SocialMutation::PersonGroupAssign { target_person_id, target_group_id, expected_relationship_revision, .. } => {
            require_permission(&actor, "group.membership.assign")?;
            if target_person_id == state.actor_account_person_id || protected(state,&target_person_id)
                || target_group_id == CORE_ADMIN_GROUP_ID { return Err(Error::new(Kind::InvalidTransition)); }
            let target = person(tx,&target_person_id)?;
            if target.relationship_revision != expected_relationship_revision { return Err(Error::new(Kind::Conflict)); }
            let destination = group(tx,&target_group_id)?;
            permission_subset(&actor,&destination.hard_permissions)?;
            tx.write(RepositoryRequest::AssignGroup { person_id:&target_person_id,group_id:&target_group_id,expected_relationship_revision })?;
            let current = person(tx,&target_person_id)?;
            json!({"target_person_id":target_person_id,"target_group_id":current.permission_group_id,
                "relationship_revision":current.relationship_revision,"governance_revision":state.governance_revision + 1})
        }
    };
    tx.write(RepositoryRequest::AdvanceRevision { expected_governance_revision:state.governance_revision })?;
    Ok(json!({"operation":operation,"result":result,"candidate_sha256":candidate["candidate_sha256"],
        "reauth_receipt_id":receipt.receipt_id()}))
}

pub(super) fn create_core<R: Repository>(tx: &mut Transaction<'_, R>, state: &Snapshot, authority: &Authority<'_>,
    kind: GovernanceProposalKind, target: String, reason: String, destination: Option<String>,
    relationship_revision: u64, governance_revision: u64) -> Result<Value> {
    require_actor(state,authority)?;
    expected(state,governance_revision)?;
    validate_group_text(&reason,2048,false)?;
    let record = person(tx,&target)?;
    if record.relationship_revision != relationship_revision { return Err(Error::new(Kind::Conflict)); }
    let removal_destination = match kind {
        GovernanceProposalKind::AddExternalCoreAdmin => {
            target_native_identity(tx,&target)?;
            if destination.is_some() || state.members.iter().any(|member|member.person_id == target
                || member.identity_person_id == record.native_identity_person_id) { return Err(Error::new(Kind::InvalidTransition)); }
            None
        }
        GovernanceProposalKind::RemoveExternalCoreAdmin => {
            if target == state.root.person_id || !state.members.iter().any(|member|member.person_id == target && member.status == "active") {
                return Err(Error::new(Kind::InvalidTransition));
            }
            let id = destination.unwrap_or_else(||NORMAL.to_owned());
            if id == CORE_ADMIN_GROUP_ID { return Err(Error::new(Kind::InvalidTransition)); }
            group(tx,&id)?;
            Some(id)
        }
        _ => return Err(invalid_request()),
    };
    let metadata = json!({"kind":kind.as_str(),"reason":reason.trim(),"target_person_id":target});
    let bytes = serde_json::to_vec(&metadata).map_err(|_|invalid_request())?;
    let hash = format!("{:x}",Sha256::digest(&bytes));
    create_content(tx,state,CreateGovernanceProposalRequest {kind,reason:reason.trim().to_owned(),
        candidate_ref:format!("metadata:{hash}"),candidate_sha256:hash,candidate_byte_length:bytes.len() as u64,
        base_revision:format!("governance:{}",state.governance_revision),target_person_id:Some(target),
        target_identity_person_id:None,desired_beichen_core_enabled:None,removal_destination_group_id:removal_destination,
        requested_by_person_id:Some(state.actor_account_person_id.clone()) },None)
}

fn require_root(state:&Snapshot,authority:&Authority<'_>) -> Result<()> {
    require_actor(state,authority)?;
    if state.actor_account_person_id != state.root.person_id { return Err(Error::new(Kind::InvalidTransition)); }
    Ok(())
}

pub(super) fn enrollment_candidate<R:Repository>(tx:&mut Transaction<'_,R>,state:&Snapshot,
    authority:&Authority<'_>,id:&str) -> Result<Value> {
    require_root(state,authority)?;
    validate_identifier(id,128)?;
    let proposal = reconcile(tx,id,state)?;
    if proposal.kind != GovernanceProposalKind::AddExternalCoreAdmin || proposal.state != GovernanceProposalState::Approved {
        return Err(Error::new(Kind::InvalidTransition));
    }
    bound_candidate(state,"beichen.governance.core.enroll",json!({"proposal_id":id,
        "target_person_id":proposal.target_person_id,"target_identity_person_id":proposal.target_identity_person_id,
        "governance_revision":proposal.governance_revision}),"GCE_")
}

pub(super) fn force_candidate<R:Repository>(tx:&mut Transaction<'_,R>,state:&Snapshot,authority:&Authority<'_>,
    target:&str,reason:&str,relationship_revision:u64,governance_revision:u64) -> Result<Value> {
    require_root(state,authority)?;
    expected(state,governance_revision)?;
    validate_group_text(reason,2048,false)?;
    let record = person(tx,target)?;
    if target == state.root.person_id || state.members.iter().any(|member|member.person_id == target
        || member.identity_person_id == record.native_identity_person_id) { return Err(Error::new(Kind::InvalidTransition)); }
    if record.relationship_revision != relationship_revision { return Err(Error::new(Kind::Conflict)); }
    let identity = target_native_identity(tx,target)?;
    bound_candidate(state,"beichen.governance.core.force_add",json!({"target_person_id":target,
        "target_identity_person_id":identity,"reason":reason.trim(),"expected_relationship_revision":relationship_revision,
        "expected_governance_revision":governance_revision}),"GCF_")
}

fn persistence_error(_:Error) -> GovernanceCredentialError {
    GovernanceCredentialError::new(GovernanceCredentialErrorKind::StateUnavailable)
}

fn internal_receipt<R:Repository>(tx:&mut Transaction<'_,R>,proposal:&GovernanceProposalRecord) -> Result<()> {
    let hash = format!("{:x}",Sha256::digest(format!("beichen.governance.internal-owner-apply.v1\0{}\0{}\0{}",
        proposal.proposal_id,proposal.kind.as_str(),proposal.candidate_sha256).as_bytes()));
    let receipt = GovernanceApplyReceiptRecord {proposal_id:proposal.proposal_id.clone(),
        receipt_id:deterministic_apply_receipt_id(&proposal.proposal_id,&proposal.candidate_sha256,
            proposal.governance_revision,"applied",&hash),candidate_sha256:proposal.candidate_sha256.clone(),
        governance_revision:proposal.governance_revision,applied:true,owner_receipt_sha256:hash,failure_code:None};
    tx.write(RepositoryRequest::InsertApplyReceipt {receipt:&receipt,now_unix_ms:unix_time_ms()?})?;
    tx.write(RepositoryRequest::SetState {proposal_id:&proposal.proposal_id,expected:GovernanceProposalState::Approved,
        state:GovernanceProposalState::Applied })
}

pub(super) fn credential_change<R:Repository>(mut tx:Transaction<'_,R>,state:&Snapshot,authority:&Authority<'_>,
    request:GovernanceRequest) -> Result<Value> {
    require_actor(state,authority)?;
    let host = authority.credentials.ok_or_else(integrity_error)?;
    match request {
        GovernanceRequest::EnrollCore {proposal_id,receipt,target_password} => {
            let candidate = enrollment_candidate(&mut tx,state,authority,&proposal_id)?;
            verify_action(state,authority,&receipt,&candidate,ReauthPurpose::OverrideContentAdopt)?;
            let proposal:GovernanceProposalRecord = tx.read(RepositoryRequest::Get {proposal_id:&proposal_id})?;
            let target = proposal.target_person_id.as_deref().ok_or_else(integrity_error)?;
            let identity = proposal.target_identity_person_id.as_deref().ok_or_else(integrity_error)?;
            if state.members.iter().any(|member|member.person_id == target || member.identity_person_id.as_deref() == Some(identity))
                || target_native_identity(&mut tx,target)? != identity { return Err(Error::new(Kind::Conflict)); }
            let current = person(&mut tx,target)?;
            let mut output = None;
            host.register_persisted(target,&target_password.0,|previous,next| {
                if previous.is_some() { return Err(GovernanceCredentialError::new(GovernanceCredentialErrorKind::StateUnavailable)); }
                consume_action(&mut tx,&receipt,&candidate).map_err(persistence_error)?;
                tx.write(RepositoryRequest::SaveCore {person_id:target,identity_person_id:identity,status:"pending",credential:next,
                    expected_status:None,expected_relationship_revision:current.relationship_revision,destination_group_id:None }).map_err(persistence_error)?;
                output = Some(tx.read::<Value>(RepositoryRequest::SocialAdmin {person_id:target}).map_err(persistence_error)?);
                tx.commit().map_err(persistence_error)
            }).map_err(|_|Error::new(Kind::InvalidTransition))?;
            output.ok_or_else(integrity_error)
        }
        GovernanceRequest::ForceAddCore {target_person_id,reason,receipt,target_password,expected_relationship_revision,
            expected_governance_revision} => {
            let candidate = force_candidate(&mut tx,state,authority,&target_person_id,&reason,
                expected_relationship_revision,expected_governance_revision)?;
            verify_action(state,authority,&receipt,&candidate,ReauthPurpose::OverrideContentAdopt)?;
            let identity = target_native_identity(&mut tx,&target_person_id)?;
            let mut output = None;
            host.register_persisted(&target_person_id,&target_password.0,|previous,next| {
                if previous.is_some() { return Err(GovernanceCredentialError::new(GovernanceCredentialErrorKind::StateUnavailable)); }
                consume_action(&mut tx,&receipt,&candidate).map_err(persistence_error)?;
                tx.write(RepositoryRequest::SaveCore {person_id:&target_person_id,identity_person_id:&identity,status:"active",credential:next,
                    expected_status:None,expected_relationship_revision,destination_group_id:Some(CORE_ADMIN_GROUP_ID) }).map_err(persistence_error)?;
                tx.write(RepositoryRequest::AdvanceRevision {expected_governance_revision:state.governance_revision}).map_err(persistence_error)?;
                output = Some(tx.read::<Value>(RepositoryRequest::SocialAdmin {person_id:&target_person_id}).map_err(persistence_error)?);
                tx.commit().map_err(persistence_error)
            }).map_err(|_|Error::new(Kind::InvalidTransition))?;
            output.ok_or_else(integrity_error)
        }
        GovernanceRequest::ApplyCore {proposal_id} => {
            validate_identifier(&proposal_id,128)?;
            let proposal = reconcile(&mut tx,&proposal_id,state)?;
            if proposal.state == GovernanceProposalState::Applied { tx.commit()?; return value(proposal); }
            if proposal.state != GovernanceProposalState::Approved { tx.commit()?; return Err(Error::new(Kind::InvalidTransition)); }
            let target = proposal.target_person_id.as_deref().ok_or_else(invalid_request)?;
            let member = state.members.iter().find(|member|member.person_id == target).ok_or_else(||Error::new(Kind::InvalidTransition))?;
            let current = person(&mut tx,target)?;
            let credential = host.state(target).map_err(|_|integrity_error())?.ok_or_else(||Error::new(Kind::InvalidTransition))?;
            let identity = member.identity_person_id.as_deref().ok_or_else(integrity_error)?;
            if credential.credential_id() != member.credential_id || credential.credential_revision() != member.credential_revision
                || credential.status() != GovernanceCredentialStatus::Ready { return Err(Error::new(Kind::Conflict)); }
            match proposal.kind {
                GovernanceProposalKind::AddExternalCoreAdmin => {
                    if member.status != "pending" || proposal.target_identity_person_id.as_deref() != Some(identity)
                        || target_native_identity(&mut tx,target)? != identity { return Err(Error::new(Kind::InvalidTransition)); }
                    tx.write(RepositoryRequest::SaveCore {person_id:target,identity_person_id:identity,status:"active",credential:&credential,
                        expected_status:Some("pending"),expected_relationship_revision:current.relationship_revision,destination_group_id:Some(CORE_ADMIN_GROUP_ID) })?;
                    internal_receipt(&mut tx,&proposal)?;
                    tx.write(RepositoryRequest::AdvanceRevision {expected_governance_revision:state.governance_revision})?;
                    let output = tx.read(RepositoryRequest::Get {proposal_id:&proposal_id})?;
                    tx.commit()?; Ok(output)
                }
                GovernanceProposalKind::RemoveExternalCoreAdmin => {
                    if target == state.root.person_id || member.status != "active" || current.permission_group_id != CORE_ADMIN_GROUP_ID {
                        return Err(Error::new(Kind::InvalidTransition));
                    }
                    let destination = proposal.removal_destination_group_id.as_deref().ok_or_else(integrity_error)?;
                    if destination == CORE_ADMIN_GROUP_ID { return Err(invalid_request()); }
                    group(&mut tx,destination)?;
                    let mut output = None;
                    host.revoke_persisted(target,|_,next| {
                        tx.write(RepositoryRequest::SaveCore {person_id:target,identity_person_id:identity,status:"removed",credential:next,
                            expected_status:Some("active"),expected_relationship_revision:current.relationship_revision,
                            destination_group_id:Some(destination) }).map_err(persistence_error)?;
                        internal_receipt(&mut tx,&proposal).map_err(persistence_error)?;
                        tx.write(RepositoryRequest::AdvanceRevision {expected_governance_revision:state.governance_revision}).map_err(persistence_error)?;
                        output = Some(tx.read::<Value>(RepositoryRequest::Get {proposal_id:&proposal_id}).map_err(persistence_error)?);
                        tx.commit().map_err(persistence_error)
                    }).map_err(|_|Error::new(Kind::InvalidTransition))?;
                    output.ok_or_else(integrity_error)
                }
                _ => Err(invalid_request()),
            }
        }
        _ => Err(invalid_request()),
    }
}

#[cfg(test)]
mod settings_contract_tests {
    use super::*;

    #[test]
    fn mutation_canonicalization_matches_pc_field_order_and_binds_cas() {
        let mutation: SocialMutation = serde_json::from_value(json!({"operation":"group_update",
            "group_id":NORMAL,"display_name":"  Editors  ","soft_prompt_description":"  Local  ",
            "hard_permissions":["system.settings","group.policy.manage"],
            "expected_group_revision":3,"expected_governance_revision":9})).unwrap();
        let normalized = mutation_value(&mutation).unwrap();
        assert_eq!(normalized["display_name"],"Editors");
        assert_eq!(normalized["soft_prompt_description"],"Local");
        assert_eq!(normalized["hard_permissions"],json!(["group.policy.manage","system.settings"]));
        assert_eq!(normalized["expected_group_revision"],3);
        assert_eq!(normalized["expected_governance_revision"],9);
        let mut altered = normalized.clone();
        altered["expected_group_revision"] = json!(4);
        assert_ne!(Sha256::digest(serde_json::to_vec(&normalized).unwrap()),
            Sha256::digest(serde_json::to_vec(&altered).unwrap()));
    }

    #[test]
    fn duplicates_unknown_permissions_and_foreign_actor_are_not_candidates() {
        assert!(canonical_permissions(&["system.settings".to_owned(),"system.settings".to_owned()]).is_err());
        assert!(canonical_permissions(&["pixel.admin".to_owned()]).is_err());
        assert!(serde_json::from_value::<SocialMutation>(json!({"operation":"group_delete",
            "group_id":NORMAL,"expected_group_revision":1,"expected_governance_revision":2,
            "actor_person_id":"PID_CLAIM"})).is_err());
    }

    #[test]
    fn maintenance_permission_is_not_assignable_even_by_core() {
        let actor = GroupRecord {group_id:CORE_ADMIN_GROUP_ID.to_owned(),display_name:"Core".to_owned(),
            soft_prompt_description:String::new(),hard_permissions:PERMISSIONS.iter().map(|name|(*name).to_owned()).collect(),
            group_revision:1,builtin_kind:Some("core_admin".to_owned()),governance_revision:2};
        assert!(permission_subset(&actor,&["memory.privileged_maintain".to_owned()]).is_err());
        assert!(permission_subset(&actor,&["workspace.write".to_owned()]).is_ok());
    }
}
