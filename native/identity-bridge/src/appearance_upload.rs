//! Local selected-source upload only. Control facts enter through the original
//! strict decoder; this module never accepts caller tickets, URLs or claims.
use std::ffi::c_void;
use std::net::{IpAddr, Ipv4Addr, Ipv6Addr, SocketAddr, SocketAddrV6};
use std::sync::{Arc, Mutex};
use std::sync::atomic::{AtomicBool, Ordering};
use std::time::Duration;

use serde::Deserialize;
use sha2::{Digest, Sha256};
use tokio::sync::Notify;
use tokio::time::Instant;
use yichen_contracts::{TransferDirection, TransferManagementRequest as Action,
    TransferManagementResponse as Response, TransferObjectRef, TransferVerifiedRangesPage, UnifiedTransferState};
use yichen_interconnect::{PinnedServerCertificate, ServerCertificateFingerprint};
use yichen_interconnect::binary_data::{BinaryDataClient, BinaryDataError, BinaryDataLimits, BinaryRangeRequest};
use yichen_transfer::client::UploadCursor;
use yichen_transfer::core::{CoreError, CoreLimits, SourceSnapshot, TransferSource};

use crate::appearance_transfer::CapturedAppearanceTask;
use crate::xingshi_archive::CurrentBinding;
use crate::workspace_proof::{self, VerifiedPeer};

type Result<T> = std::result::Result<T, String>;
pub(crate) const MAX_REQUEST_BYTES: usize = 16_384;
pub(crate) const MAX_ASSET_BYTES: usize = 1_400_000;
const CHUNK_BYTES: u32 = 65_536;
const PAGE_LIMIT: u32 = 256;

/// Only the actual local selection owner may install this veto-only callback.
/// It runs without HOSTS/auth locks and may not reenter identity or do network IO.
pub type SourceCheck = unsafe extern "C" fn(*mut c_void) -> i32;

#[derive(Clone, Deserialize)]
#[serde(deny_unknown_fields)]
pub(crate) struct UploadRequest {
    pub current: CurrentBinding,
    pub owner_session_handle: String,
    pub session_capture_handle: String,
    pub task_handle: String,
    pub transport_epoch: u64,
}

#[derive(Clone, Debug, PartialEq, Eq, Deserialize)]
#[serde(deny_unknown_fields)]
pub(crate) struct RemoteAddress {
    pub ip_octets: Vec<u8>,
    pub port: u16,
    pub ipv6_scope_id: u32,
}
impl RemoteAddress {
    pub(crate) fn socket_addr(&self) -> Result<SocketAddr> {
        let ip = match self.ip_octets.as_slice() {
            [a,b,c,d] if self.ipv6_scope_id == 0 => IpAddr::V4(Ipv4Addr::new(*a,*b,*c,*d)),
            octets if octets.len() == 16 => IpAddr::V6(Ipv6Addr::from(
                <[u8;16]>::try_from(octets).map_err(|_| "workspace.appearance_endpoint_invalid")?)),
            _ => return Err("workspace.appearance_endpoint_invalid".into()),
        };
        let forbidden_mapped = match ip {
            IpAddr::V6(ip) => ip.to_ipv4_mapped().is_some_and(|ip| ip.is_unspecified() || ip.is_loopback() || ip.is_multicast()),
            _ => false,
        };
        if self.port == 0 || ip.is_unspecified() || ip.is_loopback() || ip.is_multicast() || forbidden_mapped {
            return Err("workspace.appearance_endpoint_invalid".into());
        }
        Ok(match ip {
            IpAddr::V4(ip) => SocketAddr::new(IpAddr::V4(ip), self.port),
            IpAddr::V6(ip) => SocketAddr::V6(SocketAddrV6::new(ip, self.port, 0, self.ipv6_scope_id)),
        })
    }
}

pub(crate) struct Revocation {
    revoked: AtomicBool,
    changed: Notify,
}
impl Revocation {
    fn new() -> Self { Self { revoked:AtomicBool::new(false), changed:Notify::new() } }
    pub(crate) fn revoke(&self) {
        self.revoked.store(true, Ordering::Release);
        self.changed.notify_waiters();
    }
    pub(crate) fn check(&self) -> Result<()> {
        if self.revoked.load(Ordering::Acquire) { Err("workspace.appearance_upload_revoked".into()) } else { Ok(()) }
    }
    async fn cancelled(&self) {
        loop {
            let notified = self.changed.notified();
            tokio::pin!(notified);
            notified.as_mut().enable();
            if self.revoked.load(Ordering::Acquire) { return; }
            notified.await;
        }
    }
}

pub(crate) struct EndpointData {
    pub epoch: u64,
    pub address: RemoteAddress,
    pub endpoint: SocketAddr,
    pub pinned: PinnedServerCertificate,
    peer_certificate: String,
    peer_fingerprint: String,
    revoked: Revocation,
}
pub(crate) struct CapturedEndpoint { pub data: Arc<EndpointData> }
impl CapturedEndpoint {
    pub(crate) fn new(epoch: u64, address: RemoteAddress, peer: &VerifiedPeer) -> Result<Self> {
        let endpoint = address.socket_addr()?;
        let der = workspace_proof::decode_base64url(&peer.certificate, 65_536)?;
        let fingerprint = ServerCertificateFingerprint::parse(peer.fingerprint.clone())
            .map_err(|_| "workspace.peer_certificate_invalid")?;
        let pinned = PinnedServerCertificate::new(peer.license.device_id().as_str(), der, fingerprint)
            .map_err(|_| "workspace.peer_certificate_invalid")?;
        Ok(Self { data:Arc::new(EndpointData { epoch,address,endpoint,pinned,
            peer_certificate:peer.certificate.clone(),peer_fingerprint:peer.fingerprint.clone(),revoked:Revocation::new() }) })
    }
    pub(crate) fn check_peer(&self, peer: &VerifiedPeer) -> Result<()> {
        self.data.revoked.check()?;
        if self.data.peer_certificate != peer.certificate || self.data.peer_fingerprint != peer.fingerprint {
            return Err("workspace.appearance_transport_stale".into());
        }
        Ok(())
    }
}
impl Drop for CapturedEndpoint { fn drop(&mut self) { self.data.revoked.revoke(); } }

#[derive(Clone)]
struct DecodedTicket { action: Action, response: Response }
#[derive(Clone, Copy, PartialEq, Eq)]
enum Phase { Fresh, Running, Staged, Failed, Unknown }

pub(crate) struct UploadMaterial {
    ticket: Option<DecodedTicket>,
    query: Option<Response>,
    pages: Vec<TransferVerifiedRangesPage>,
    pages_invalid: bool,
    phase: Phase,
    running: Option<Arc<Revocation>>,
}
impl UploadMaterial {
    pub(crate) fn new() -> Self {
        Self { ticket:None,query:None,pages:Vec::new(),pages_invalid:false,phase:Phase::Fresh,running:None }
    }
    pub(crate) fn running(&self) -> bool { self.phase == Phase::Running }
    pub(crate) fn ticket_expired(&self, now: u64) -> bool {
        self.ticket.as_ref().is_some_and(|ticket| match &ticket.response {
            Response::Enqueued {ticket,..} | Response::Ticket {ticket,..} => now >= ticket.expires_at_unix_ms,
            _ => false,
        })
    }
    pub(crate) fn flow_phase(&self) -> Result<crate::appearance_upload_flow::UploadPhase> {
        use crate::appearance_upload_flow::UploadPhase;
        Ok(match self.phase {
            Phase::Fresh => UploadPhase::Fresh,
            Phase::Staged => UploadPhase::Staged,
            Phase::Failed => UploadPhase::Failed,
            Phase::Unknown => UploadPhase::Unknown,
            Phase::Running => return Err("workspace.appearance_upload_busy".into()),
        })
    }

    /// This sees only successfully strict-decoded original responses. Unrelated
    /// control calls remain usable but cannot reset a run or an unknown outcome.
    pub(crate) fn observe(&mut self, task: &CapturedAppearanceTask, action: &Action, response: &Response) {
        if task.descriptor().direction != TransferDirection::Upload || task.descriptor().chunk_bytes != CHUNK_BYTES
            || self.phase != Phase::Fresh { return; }
        match (action, response) {
            (Action::Enqueue { .. } | Action::RenewTicket { .. } | Action::Resume { .. },
                Response::Enqueued { .. } | Response::Ticket { .. }) => {
                self.ticket = Some(DecodedTicket { action:action.clone(),response:response.clone() });
                self.query = None; self.pages.clear(); self.pages_invalid = false;
            }
            (Action::Query { .. }, Response::Task { .. }) if self.ticket.is_some() => {
                self.query = Some(response.clone()); self.pages.clear(); self.pages_invalid = false;
            }
            (Action::VerifiedRanges { expected_revision,after_offset,limit,.. }, Response::VerifiedRanges { page })
                if self.ticket.is_some() && self.query.is_some() => {
                let Some(Response::Task { task:status,.. }) = &self.query else { return; };
                // With original 64KiB chunks, an appearance has at most 22
                // ranges. One original limit-256 page must therefore be final.
                if self.pages_invalid || !self.pages.is_empty() || *limit != PAGE_LIMIT || after_offset.is_some()
                    || *expected_revision != status.revision || page.revision != status.revision
                    || page.next_after_offset.is_some() || page.chunks.len() > MAX_ASSET_BYTES.div_ceil(CHUNK_BYTES as usize) {
                    self.pages_invalid = true;
                } else { self.pages.push(page.clone()); }
            }
            _ => {}
        }
    }

    pub(crate) fn begin(&mut self, task: &CapturedAppearanceTask, endpoint: Arc<EndpointData>, now: u64) -> Result<UploadLease> {
        if self.phase != Phase::Fresh { return Err(match self.phase {
            Phase::Running => "workspace.appearance_upload_busy", Phase::Unknown => "transfer.effect_uncertain",
            _ => "workspace.appearance_upload_consumed",
        }.into()); }
        let descriptor = task.descriptor();
        if descriptor.direction != TransferDirection::Upload || descriptor.chunk_bytes != CHUNK_BYTES
            || descriptor.total_bytes == 0 || descriptor.total_bytes > MAX_ASSET_BYTES as u64 {
            return Err("transfer.invalid_request".into());
        }
        let ticket = self.ticket.clone().ok_or("workspace.appearance_upload_not_ready")?;
        task.validate_response(&ticket.action, &ticket.response, now).map_err(str::to_owned)?;
        let query = self.query.clone().ok_or("workspace.appearance_upload_not_ready")?;
        task.validate_response(&Action::Query {identity:descriptor.identity.clone()}, &query, now).map_err(str::to_owned)?;
        let Response::Task { task:status,.. } = &query else { return Err("transfer.invalid_state".into()); };
        if !matches!(status.state, UnifiedTransferState::Queued | UnifiedTransferState::Admitted | UnifiedTransferState::Transferring) {
            return Err("transfer.invalid_state".into());
        }
        if self.pages_invalid || self.pages.len() != 1 { return Err("workspace.appearance_upload_not_ready".into()); }
        let page = self.pages[0].clone();
        let mut supplied = false;
        let cursor = UploadCursor::from_verified_pages(descriptor, status.revision, CoreLimits::default(), |after| {
            if supplied || after.is_some() { return Err(CoreError::InvalidContract); }
            supplied = true; Ok(page.clone())
        }).map_err(map_core)?;
        endpoint.revoked.check()?;
        let cancellation = Arc::new(Revocation::new());
        self.phase = Phase::Running; self.running = Some(cancellation.clone());
        Ok(UploadLease { task:task.clone(),endpoint,ticket,cursor:Some(cursor),cancellation,network_started:AtomicBool::new(false),
            observation:Mutex::new(crate::appearance_observation::RangeObservation::default()) })
    }
    pub(crate) fn matches(&self, lease: &UploadLease) -> bool {
        self.phase == Phase::Running && self.running.as_ref().is_some_and(|cancel| Arc::ptr_eq(cancel, &lease.cancellation))
    }
    pub(crate) fn finish(&mut self, lease: &UploadLease, success: bool) {
        if self.matches(lease) {
            self.phase = if success { Phase::Staged } else if lease.network_started() { Phase::Unknown } else { Phase::Failed };
            if let Some(cancel) = self.running.take() { cancel.revoke(); }
        }
    }
}
impl Drop for UploadMaterial { fn drop(&mut self) { if let Some(cancel) = &self.running { cancel.revoke(); } } }

pub(crate) struct UploadLease {
    pub task: CapturedAppearanceTask,
    pub endpoint: Arc<EndpointData>,
    ticket: DecodedTicket,
    cursor: Option<UploadCursor>,
    cancellation: Arc<Revocation>,
    network_started: AtomicBool,
    observation: Mutex<crate::appearance_observation::RangeObservation>,
}
impl UploadLease {
    pub(crate) fn check(&self, now: u64) -> Result<()> {
        self.cancellation.check()?; self.endpoint.revoked.check()?;
        self.task.validate_response(&self.ticket.action, &self.ticket.response, now).map_err(str::to_owned)
    }
    pub(crate) fn network_started(&self) -> bool { self.network_started.load(Ordering::Acquire) }
    pub(crate) fn record_upload_attempt(&self) { self.network_started.store(true, Ordering::Release); }
    pub(crate) fn observation(&self) -> crate::appearance_observation::RangeObservation {
        self.observation.lock().map(|row| *row).unwrap_or(crate::appearance_observation::RangeObservation {
            incomplete:true,..crate::appearance_observation::RangeObservation::default() })
    }
    fn observe(&self, update: impl FnOnce(&mut crate::appearance_observation::RangeObservation)) {
        if let Ok(mut row)=self.observation.lock() { update(&mut row); }
    }
    pub(crate) fn error(&self, code: String) -> String {
        if self.network_started() { "transfer.effect_uncertain".into() } else { code }
    }
    async fn cancelled(&self) {
        tokio::select! { _ = self.cancellation.cancelled() => {}, _ = self.endpoint.revoked.cancelled() => {} }
    }
    fn ticket(&self) -> (&str, u64) {
        match &self.ticket.response {
            Response::Enqueued { ticket,.. } | Response::Ticket { ticket,.. } => (ticket.bearer.expose(),ticket.expires_at_unix_ms),
            _ => unreachable!("only strict-decoded tickets are captured"),
        }
    }
}

struct SnapshotSource<'a> {
    snapshot: SourceSnapshot,
    bytes: &'a [u8],
    current: &'a dyn Fn() -> Result<()>,
}
impl TransferSource for SnapshotSource<'_> {
    fn describe(&self) -> std::result::Result<SourceSnapshot, CoreError> {
        (self.current)().map_err(|_| CoreError::Conflict)?;
        Ok(self.snapshot.clone())
    }
    fn read_chunk(&mut self, object: &TransferObjectRef, offset: u64, length: u32) -> std::result::Result<Vec<u8>, CoreError> {
        self.describe()?;
        if object != &self.snapshot.object { return Err(CoreError::Conflict); }
        let start = usize::try_from(offset).map_err(|_| CoreError::InvalidContract)?;
        let end = start.checked_add(length as usize).ok_or(CoreError::InvalidContract)?;
        let bytes = self.bytes.get(start..end).ok_or(CoreError::InvalidContract)?.to_vec();
        self.describe()?; Ok(bytes)
    }
}

pub(crate) fn asset_sha256(bytes: &[u8]) -> String { format!("{:x}",Sha256::digest(bytes)) }

/// All runtime/client ownership stays on this stack, outside the Host map. The
/// supplied checkpoint briefly enters Host and returns before any await/callback.
pub(crate) fn execute(lease: &mut UploadLease, bytes: &[u8], source_current: &dyn Fn() -> Result<()>,
    checkpoint: &dyn Fn(&UploadLease) -> Result<()>) -> Result<String> {
    if bytes.len() > MAX_ASSET_BYTES || bytes.len() as u64 != lease.task.binding().asset.byte_length
        || asset_sha256(bytes) != lease.task.binding().asset.sha256 { return Err("transfer.integrity".into()); }
    let mut cursor = lease.cursor.take().ok_or("workspace.appearance_upload_consumed")?;
    let descriptor = lease.task.descriptor();
    let mut source = SnapshotSource { snapshot:SourceSnapshot { object:descriptor.source.clone(),total_bytes:descriptor.total_bytes },bytes,current:source_current };
    let runtime = tokio::runtime::Builder::new_multi_thread().worker_threads(1).max_blocking_threads(2).enable_all()
        .build().map_err(|_| "transfer.source_unavailable")?;
    runtime.block_on(async {
        source_current()?; checkpoint(lease)?;
        let now = crate::host::now_ms()?;
        let expires = lease.ticket().1.min(lease.task.session_deadline());
        let remaining = expires.checked_sub(now).filter(|value| *value > 0).ok_or("workspace.session_expired")?;
        // One asset must fit the existing Android maintenance batch, not the
        // much longer credential lease. A timeout after an upload stays Unknown.
        let deadline = Instant::now() + Duration::from_millis(remaining.min(20_000));
        let mut client = tokio::select! {
            biased;
            _ = lease.cancelled() => return Err("workspace.appearance_upload_revoked".into()),
            result = tokio::time::timeout_at(deadline, BinaryDataClient::connect(lease.endpoint.endpoint,&lease.endpoint.pinned,BinaryDataLimits::default())) =>
                result.map_err(|_| "workspace.timeout")?.map_err(map_binary)?,
        };
        let result: Result<String> = async {
            source_current()?; checkpoint(lease)?;
            loop {
                source_current()?; checkpoint(lease)?;
                let Some(chunk) = cursor.read_next(&mut source).map_err(map_core)? else { break; };
                if !chunk.already_verified {
                    source_current()?; checkpoint(lease)?;
                    let range = BinaryRangeRequest { transfer_id:descriptor.identity.transfer_id.clone(),object:descriptor.sink.clone(),
                        direction:TransferDirection::Upload,offset:chunk.offset,length:chunk.bytes.len() as u32 };
                    // Once upload is invoked, conservatively retain Unknown on
                    // any failure. Neither a timeout nor 204 proves a commit.
                    lease.record_upload_attempt();
                    lease.observe(|row| row.attempt());
                    let hash = tokio::select! {
                        biased;
                        _ = lease.cancelled() => return Err("workspace.appearance_upload_revoked".into()),
                        result = tokio::time::timeout_at(deadline,client.upload(lease.ticket().0,&range,&chunk.bytes,&chunk.sha256)) =>
                            result.map_err(|_| "workspace.timeout")?.map_err(map_binary)?,
                    };
                    if hash != chunk.sha256 { return Err("transfer.integrity".into()); }
                    lease.observe(|row| row.confirmed(chunk.bytes.len() as u64));
                } else {
                    lease.observe(|row| row.skipped(chunk.bytes.len() as u64));
                }
                source_current()?; checkpoint(lease)?;
            }
            let hash = cursor.completed_sha256().map_err(map_core)?;
            if hash != lease.task.binding().asset.sha256 { return Err("transfer.integrity".into()); }
            source_current()?; checkpoint(lease)?; Ok(hash)
        }.await;
        let closed = client.close_until(Instant::now()+Duration::from_secs(5)).await.map_err(map_binary);
        let hash = result?; closed?;
        source_current()?; checkpoint(lease)?; Ok(hash)
    })
}

fn map_core(error: CoreError) -> String {
    match error { CoreError::Integrity => "transfer.integrity", CoreError::Conflict => "transfer.conflict",
        CoreError::LimitExceeded => "transfer.limited", CoreError::InvalidContract => "transfer.invalid_request",
        _ => "transfer.source_unavailable" }.into()
}
fn map_binary(error: BinaryDataError) -> String {
    match error { BinaryDataError::Unauthorized => "transfer.denied", BinaryDataError::Revoked => "transfer.revoked",
        BinaryDataError::Conflict => "transfer.conflict", BinaryDataError::Integrity => "transfer.integrity",
        BinaryDataError::Limited => "transfer.limited", BinaryDataError::InvalidRequest => "transfer.invalid_request",
        _ => "transfer.source_unavailable" }.into()
}

#[cfg(test)]
mod tests {
    use super::*;
    use yichen_contracts::{TransferChecksumAlgorithm, UnifiedTransferDescriptor, UnifiedTransferIdentity, VerifiedTransferChunk};

    fn descriptor(bytes: &[u8]) -> UnifiedTransferDescriptor {
        let object=TransferObjectRef {domain:"pixel.appearance".into(),object_id:"original-local-asset".into(),
            version:asset_sha256(bytes),binding_generation:1};
        UnifiedTransferDescriptor {identity:UnifiedTransferIdentity {protocol_version:1,source_id:"original-source".into(),
            transfer_id:"original-transfer".into(),idempotency_key:"original-operation".into()},
            direction:TransferDirection::Upload,source:object.clone(),sink:object,total_bytes:bytes.len() as u64,
            chunk_bytes:CHUNK_BYTES,checksum_algorithm:TransferChecksumAlgorithm::Sha256,expected_sha256:Some(asset_sha256(bytes))}
    }

    #[test]
    fn appearance_upload_original_cursor_hashes_verified_sparse_bytes_and_final_partial_chunk() {
        let bytes:Vec<u8>=(0..150_000).map(|index|(index%251) as u8).collect();let descriptor=descriptor(&bytes);
        let page=TransferVerifiedRangesPage {identity:descriptor.identity.clone(),revision:8,next_after_offset:None,
            chunks:vec![VerifiedTransferChunk {offset:65_536,length:65_536,sha256:asset_sha256(&bytes[65_536..131_072])}]};
        let mut cursor=UploadCursor::from_verified_pages(&descriptor,8,CoreLimits::default(),|_|Ok(page.clone())).unwrap();
        let checks=std::cell::Cell::new(0usize);
        let current=|| {checks.set(checks.get()+1);Ok(())};
        let mut source=SnapshotSource {snapshot:SourceSnapshot {object:descriptor.source.clone(),total_bytes:descriptor.total_bytes},
            bytes:&bytes,current:&current};
        let mut ranges=Vec::new();
        while let Some(chunk)=cursor.read_next(&mut source).unwrap() { ranges.push((chunk.offset,chunk.bytes.len(),chunk.already_verified)); }
        assert_eq!(ranges,vec![(0,65_536,false),(65_536,65_536,true),(131_072,18_928,false)]);
        assert_eq!(cursor.completed_sha256().unwrap(),asset_sha256(&bytes));assert!(checks.get()>=12);
        let mut corrupt=bytes.clone();corrupt[65_536]^=1;
        let mut cursor=UploadCursor::from_verified_pages(&descriptor,8,CoreLimits::default(),|_|Ok(page.clone())).unwrap();
        let mut source=SnapshotSource {snapshot:SourceSnapshot {object:descriptor.source.clone(),total_bytes:descriptor.total_bytes},
            bytes:&corrupt,current:&current};
        cursor.read_next(&mut source).unwrap();
        assert!(matches!(cursor.read_next(&mut source),Err(CoreError::Integrity)));
    }

    #[test]
    fn appearance_upload_original_cursor_rejects_unaligned_ranges_and_source_revocation() {
        let bytes=vec![1u8;70_000];let descriptor=descriptor(&bytes);
        let mut page=TransferVerifiedRangesPage {identity:descriptor.identity.clone(),revision:8,next_after_offset:None,
            chunks:vec![VerifiedTransferChunk {offset:1,length:65_536,sha256:asset_sha256(&bytes[..65_536])}]};
        assert!(UploadCursor::from_verified_pages(&descriptor,8,CoreLimits::default(),|_|Ok(page.clone())).is_err());
        page.chunks.clear();page.revision=9;
        assert!(UploadCursor::from_verified_pages(&descriptor,8,CoreLimits::default(),|_|Ok(page.clone())).is_err());
        page.revision=8;
        let mut cursor=UploadCursor::from_verified_pages(&descriptor,8,CoreLimits::default(),|_|Ok(page.clone())).unwrap();
        let checks=std::cell::Cell::new(0usize);
        let current=|| {checks.set(checks.get()+1);if checks.get()>2 {Err("workspace.appearance_selection_changed".into())} else {Ok(())}};
        let mut source=SnapshotSource {snapshot:SourceSnapshot {object:descriptor.source,total_bytes:descriptor.total_bytes},bytes:&bytes,current:&current};
        assert!(matches!(cursor.read_next(&mut source),Err(CoreError::Conflict)));
        assert!(!Revocation::new().revoked.load(Ordering::Acquire));
        let revoked=Revocation::new();revoked.revoke();assert!(revoked.check().is_err());
    }
}
