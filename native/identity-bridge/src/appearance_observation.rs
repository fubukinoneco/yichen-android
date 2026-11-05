//! Bounded local observation only. None of these counters authorize or resume work.
use serde::Serialize;
use serde_json::{Value, json};
use sha2::{Digest, Sha256};

const MAX_COUNT: u64 = i64::MAX as u64;

pub(crate) fn digest(value: impl Serialize) -> Option<String> {
    serde_json::to_vec(&value).ok().map(|bytes| format!("{:x}", Sha256::digest(bytes)))
}
pub(crate) fn bytes_digest(bytes: &[u8]) -> String { format!("{:x}", Sha256::digest(bytes)) }
fn hex(value: &str) -> bool { value.len() == 64 && value.bytes().all(|c| c.is_ascii_digit() || (b'a'..=b'f').contains(&c)) }
fn add(value: &mut u64, amount: u64, incomplete: &mut bool) {
    match value.checked_add(amount).filter(|sum| *sum <= MAX_COUNT) {
        Some(sum) => *value = sum,
        None => { *value = MAX_COUNT; *incomplete = true; }
    }
}

#[derive(Clone, Copy, Default)]
pub(crate) struct RangeObservation {
    pub calls: u64,
    pub confirmed_ranges: u64,
    pub confirmed_bytes: u64,
    pub skipped_ranges: u64,
    pub skipped_bytes: u64,
    pub incomplete: bool,
}
impl RangeObservation {
    pub(crate) fn attempt(&mut self) { add(&mut self.calls, 1, &mut self.incomplete); }
    pub(crate) fn confirmed(&mut self, bytes: u64) {
        add(&mut self.confirmed_ranges, 1, &mut self.incomplete);
        add(&mut self.confirmed_bytes, bytes, &mut self.incomplete);
    }
    pub(crate) fn skipped(&mut self, bytes: u64) {
        add(&mut self.skipped_ranges, 1, &mut self.incomplete);
        add(&mut self.skipped_bytes, bytes, &mut self.incomplete);
    }
}

#[derive(Clone)]
pub(crate) struct PublicationObservation {
    path: &'static str,
    source_digest: String,
    session_digest: String,
    scope_digest: String,
    generation: u64,
    epoch: u64,
    version: String,
    manifest_sha256: String,
    asset_count: u64,
    sequence: u64,
    summary_count: u64,
    first_missing: Option<u64>,
    remaining_missing: Option<u64>,
    ranges: RangeObservation,
    published: bool,
    incomplete: bool,
    task_digest: Option<String>,
    operation_digest: Option<String>,
    asset_sha256: Option<String>,
    receipt_digest: Option<String>,
    last_terminal_digest: Option<String>,
}
impl PublicationObservation {
    pub(crate) fn new(path: &'static str, source: impl Serialize, session: &str, generation: u64,
        epoch: u64, version: &str, manifest_sha256: &str, asset_count: usize) -> Option<Self> {
        if !matches!(path, "personal" | "server") || !hex(version) || !hex(manifest_sha256)
            || generation > MAX_COUNT || epoch > MAX_COUNT || asset_count > 512 { return None; }
        let source_digest = digest(("appearance-observation-source.v1", source))?;
        let session_digest = digest(("appearance-observation-session.v1", session))?;
        let scope_digest = digest(("appearance-observation-scope.v1", path, &source_digest,
            &session_digest, generation, epoch, version, manifest_sha256))?;
        Some(Self {path,source_digest,session_digest,scope_digest,generation,epoch,version:version.into(),
            manifest_sha256:manifest_sha256.into(),asset_count:asset_count as u64,sequence:0,summary_count:0,
            first_missing:None,remaining_missing:None,ranges:RangeObservation::default(),published:false,incomplete:false,
            task_digest:None,operation_digest:None,asset_sha256:None,receipt_digest:None,last_terminal_digest:None})
    }
    pub(crate) fn same_scope(&self, other: &Self) -> bool { self.scope_digest == other.scope_digest }
    pub(crate) fn same_binding(&self, other: &Self) -> bool {
        self.same_publication(other) && self.session_digest == other.session_digest && self.generation == other.generation
    }
    pub(crate) fn bind_instance(&mut self, instance: impl Serialize) -> bool {
        if let Some(value)=digest(("appearance-observation-instance.v1",&self.scope_digest,instance)) {
            self.scope_digest=value; true
        } else { self.incomplete=true; false }
    }
    pub(crate) fn same_publication(&self, other: &Self) -> bool {
        self.path == other.path && self.source_digest == other.source_digest && self.epoch == other.epoch
            && self.version == other.version && self.manifest_sha256 == other.manifest_sha256
    }
    pub(crate) fn summary(&mut self, missing: usize, published: bool) {
        if missing > self.asset_count as usize { self.incomplete = true; return; }
        // Repeated unchanged probes are outside the already published operation.
        if self.published && published && missing == 0 { return; }
        add(&mut self.summary_count, 1, &mut self.incomplete);
        self.first_missing.get_or_insert(missing as u64);
        self.remaining_missing = Some(missing as u64);
        self.published |= published;
    }
    pub(crate) fn published(&mut self) { self.published = true; self.remaining_missing = Some(0); }
    pub(crate) fn incomplete(&mut self) { self.incomplete = true; }
    pub(crate) fn task(&mut self, identity: impl Serialize, operation: &str, asset_sha256: &str) {
        let task = digest(("appearance-observation-task.v1", identity));
        let operation = digest(("appearance-observation-operation.v1", operation));
        if task.is_none() || operation.is_none() || !hex(asset_sha256) { self.incomplete = true; return; }
        self.task_digest = task; self.operation_digest = operation; self.asset_sha256 = Some(asset_sha256.into());
        self.receipt_digest = None;
    }
    pub(crate) fn receipt(&mut self, receipt: impl Serialize) {
        self.receipt_digest = digest(("appearance-observation-receipt.v1", receipt));
        if self.receipt_digest.is_none() { self.incomplete = true; }
    }
    pub(crate) fn ranges(&mut self, ranges: RangeObservation, success: bool) {
        add(&mut self.ranges.calls, ranges.calls, &mut self.incomplete);
        add(&mut self.ranges.confirmed_ranges, ranges.confirmed_ranges, &mut self.incomplete);
        add(&mut self.ranges.confirmed_bytes, ranges.confirmed_bytes, &mut self.incomplete);
        add(&mut self.ranges.skipped_ranges, ranges.skipped_ranges, &mut self.incomplete);
        add(&mut self.ranges.skipped_bytes, ranges.skipped_bytes, &mut self.incomplete);
        self.incomplete |= ranges.incomplete || !success || ranges.calls != ranges.confirmed_ranges;
    }
    pub(crate) fn range_attempt(&mut self) { self.ranges.attempt(); self.incomplete |= self.ranges.incomplete; }
    pub(crate) fn range_confirmed(&mut self, bytes: u64) { self.ranges.confirmed(bytes); self.incomplete |= self.ranges.incomplete; }
    pub(crate) fn range_skipped(&mut self, bytes: u64) { self.ranges.skipped(bytes); self.incomplete |= self.ranges.incomplete; }
    pub(crate) fn snapshot(&mut self, call: &'static str) -> Option<Value> {
        if !matches!(call,"capture"|"prepare"|"decode"|"asset"|"next"|"upload"|"metadata") { return None; }
        let terminal_digest=if self.published { digest((self.incomplete,self.summary_count,self.first_missing,self.remaining_missing,
            self.ranges.calls,self.ranges.confirmed_ranges,self.ranges.confirmed_bytes,self.ranges.skipped_ranges,
            self.ranges.skipped_bytes,&self.task_digest,&self.operation_digest,&self.asset_sha256,&self.receipt_digest)) } else {None};
        if terminal_digest.is_some() && terminal_digest == self.last_terminal_digest { return None; }
        add(&mut self.sequence, 1, &mut self.incomplete);
        let complete = self.published && self.summary_count > 0 && !self.incomplete
            && self.ranges.calls == self.ranges.confirmed_ranges;
        let value=json!({"schema_version":1,"metric":"host_checksum_confirmed_h2_business_payload_bytes",
            "path":self.path,"source_digest":self.source_digest,"session_digest":self.session_digest,
            "scope_digest":self.scope_digest,"native_generation":self.generation,"owner_epoch":self.epoch,
            "content_version":self.version,"manifest_sha256":self.manifest_sha256,"asset_count":self.asset_count,
            "sequence":self.sequence,"call":call,"call_digest":digest((&self.scope_digest,self.sequence,call))?,
            "summary_count":self.summary_count,"first_missing_asset_count":self.first_missing,
            "remaining_missing_asset_count":self.remaining_missing,"upload_call_count":self.ranges.calls,
            "confirmed_range_count":self.ranges.confirmed_ranges,"confirmed_payload_bytes":self.ranges.confirmed_bytes,
            "verified_skip_range_count":self.ranges.skipped_ranges,"verified_skip_payload_bytes":self.ranges.skipped_bytes,
            "published":self.published,"observation_continuous":!self.incomplete,"native_scope_complete":complete,
            "publication_payload_bytes":complete.then_some(self.ranges.confirmed_bytes),
            "task_digest":self.task_digest,"operation_digest":self.operation_digest,
            "asset_sha256":self.asset_sha256,"receipt_digest":self.receipt_digest});
        self.last_terminal_digest=terminal_digest;
        Some(value)
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    fn observation() -> PublicationObservation {
        PublicationObservation::new("personal",("host","source"),"session",7,3,&"a".repeat(64),&"b".repeat(64),1).unwrap()
    }
    #[test]
    fn appearance_observation_complete_zero_requires_metadata_and_full_scope() {
        let mut row=observation();
        assert!(row.snapshot("capture").unwrap()["publication_payload_bytes"].is_null());
        row.summary(0,false); row.published();
        let value=row.snapshot("decode").unwrap();
        assert_eq!(value["native_scope_complete"],true); assert_eq!(value["publication_payload_bytes"],0);
        assert_eq!(value["first_missing_asset_count"],0); assert_eq!(value["sequence"],2);
    }
    #[test]
    fn appearance_observation_counts_calls_not_coverage_and_keeps_partial_unknown() {
        let mut row=observation(); row.summary(1,false);
        let mut ranges=RangeObservation::default(); ranges.skipped(65_536);
        ranges.attempt(); ranges.confirmed(65_536); ranges.attempt(); ranges.confirmed(65_536);
        ranges.attempt(); row.ranges(ranges,false); row.summary(0,true);
        let value=row.snapshot("upload").unwrap();
        assert_eq!(value["upload_call_count"],3); assert_eq!(value["confirmed_payload_bytes"],131_072);
        assert_eq!(value["verified_skip_payload_bytes"],65_536); assert_eq!(value["first_missing_asset_count"],1);
        assert_eq!(value["native_scope_complete"],false); assert!(value["publication_payload_bytes"].is_null());
    }
    #[test]
    fn appearance_observation_overflow_and_epoch_changes_cannot_create_zero() {
        let mut row=observation(); row.sequence=MAX_COUNT; row.summary(0,true);
        assert_eq!(row.snapshot("metadata").unwrap()["native_scope_complete"],false);
        let other=PublicationObservation::new("personal",("host","source"),"session",7,4,&"a".repeat(64),&"b".repeat(64),1).unwrap();
        assert!(!row.same_publication(&other));
        let mut ranges=RangeObservation {confirmed_bytes:MAX_COUNT,..RangeObservation::default()};
        ranges.confirmed(1); assert!(ranges.incomplete); assert_eq!(ranges.confirmed_bytes,MAX_COUNT);
    }
    #[test]
    fn appearance_observation_response_limits_drop_only_observation_before_business_failure() {
        for limit in [16_384usize,32_768] {
            let value=json!({"business":"x".repeat(limit-80),"appearance_observation":observation().snapshot("capture")});
            let mut output=std::ptr::null_mut(); let mut size=0usize;
            assert_eq!(unsafe {crate::response_with_limit(Ok(value),&mut output,&mut size,Some((limit,"transfer.effect_uncertain")))},0);
            let envelope:Value=serde_json::from_slice(unsafe {std::slice::from_raw_parts(output,size)}).unwrap();
            unsafe {crate::yichen_identity_free(output,size)};
            assert!(size<=limit); assert_eq!(envelope["ok"],true);
            assert_eq!(envelope["result"]["business"].as_str().unwrap().len(),limit-80);
            assert!(envelope["result"]["appearance_observation"].is_null());
        }
    }
    #[test]
    fn appearance_observation_safe_projection_never_exports_source_or_task_strings() {
        let mut row=observation(); row.task(("PRIVATE_TASK","PRIVATE_SOURCE"),"PRIVATE_OPERATION",&"c".repeat(64));
        row.receipt(("PRIVATE_RECEIPT","PRIVATE_TICKET")); row.summary(0,true);
        let text=serde_json::to_string(&row.snapshot("metadata").unwrap()).unwrap();
        assert!(!text.contains("PRIVATE")); assert!(text.len()<4096);
        let mut cold=observation(); cold.incomplete(); cold.summary(0,true);
        assert_eq!(cold.snapshot("capture").unwrap()["native_scope_complete"],false);
    }
    #[test]
    fn appearance_observation_distinguishes_restored_version_scopes_and_suppresses_only_unchanged_terminal() {
        let mut first=observation(); let mut restored=observation();
        assert!(first.bind_instance("original-publication-handle")); assert!(restored.bind_instance("restored-publication-handle"));
        assert!(first.same_binding(&restored)); assert!(!first.same_scope(&restored));
        first.summary(0,true);
        assert_eq!(first.snapshot("metadata").unwrap()["sequence"],1);
        for _ in 0..100 { first.summary(0,true); assert!(first.snapshot("metadata").is_none()); }
        first.incomplete();
        let failed=first.snapshot("metadata").unwrap();
        assert_eq!(failed["sequence"],2); assert_eq!(failed["native_scope_complete"],false);
        assert!(first.snapshot("capture").is_none());
        restored.summary(0,true); assert_eq!(restored.snapshot("metadata").unwrap()["sequence"],1);
    }
    #[test]
    fn appearance_observation_hooks_follow_original_successful_h2_checks_only_source_contract() {
        for (source,upload,checksum) in [
            (include_str!("appearance_upload.rs"),"client.upload(","if hash != chunk.sha256"),
            (include_str!("server_member_appearance.rs"),"binary.upload(","if staged!=chunk.sha256")
        ] {
            let start=source.find("if !chunk.already_verified").unwrap();
            let loop_body=&source[start..];
            let attempted=loop_body.find(".attempt()").or_else(||loop_body.find(".range_attempt()")).unwrap();
            let upload=loop_body.find(upload).unwrap();
            let checksum=loop_body.find(checksum).unwrap();
            let confirmed=loop_body.find(".confirmed(").or_else(||loop_body.find(".range_confirmed(")).unwrap();
            let skipped=loop_body.find(".skipped(").or_else(||loop_body.find(".range_skipped(")).unwrap();
            assert!(attempted<upload && upload<checksum && checksum<confirmed && confirmed<skipped);
        }
    }
}
