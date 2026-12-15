//! Android-owned payload leases. Historical descriptors and transfer receipts are not leases.
use std::collections::{BTreeMap, BTreeSet};
use std::fs::{self, File, OpenOptions};
use std::io::{Read, Write};
use std::path::{Path, PathBuf};
use std::sync::{Mutex, OnceLock};
use serde::{Deserialize, Serialize};
use serde_json::{Value, json};
use sha2::{Digest, Sha256};

type Result<T> = std::result::Result<T, String>;
const INVALID: &str = "mobile.payload_cache.invalid";
pub(crate) const EXPIRED: &str = "mobile.chat_media.expired";
const MAX_RECORDS: usize = 8192;
const MAX_TOMBSTONES: usize = 2048;

#[derive(Deserialize)]
#[serde(tag="action", rename_all="snake_case", deny_unknown_fields)]
pub(crate) enum Command {
    Reserve { path:String, sha256:Option<String>, size_bytes:Option<u64>, lease:String, scope:String },
    Commit { path:String, lease:String, sha256:Option<String>, size_bytes:Option<u64> },
    Publish { path:String, lease:String, source_path:String, source_lease:String, sha256:String, size_bytes:u64 },
    Bind { path:String, lease:String, next_lease:String, scope:String },
    RetainImageDraft { scope:String, media_id:String, sha256:String, size_bytes:u64 },
    Coordinate { path:String, lease:String, next_lease:String, scope:String, journal:String, operation:String, fingerprint:String },
    Advance { lease:String, phase:OwnerPhase },
    Abort { lease:String, keep_origin:bool },
    Settle { lease:String },
    Release { lease:String },
    CloseScope { scope:String },
    Inspect { path:String },
    Owners { after:Option<String>, limit:u32 },
    #[serde(skip_deserializing)]
    RequireServerImage { path:String, journal:String, operation:String, media_id:String, sha256:String, size_bytes:u64 },
    #[serde(skip_deserializing)]
    RequirePersonalImage { scope:String, journal:String, operation:String, fingerprint:String, media_id:String, sha256:String, size_bytes:u64 },
    #[serde(skip_deserializing)]
    RequireGuestRunImage { scope:String, run_id:String, sha256:String, size_bytes:u64 },
}
#[derive(Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
struct Lease { scope:String, state:String, process:String, closed:bool,
    #[serde(default,skip_serializing_if="Option::is_none")] coordination:Option<Coordination> }
#[derive(Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all="snake_case")]
pub(crate) enum OwnerPhase { Preparing, Durable, EffectStarted, EffectComplete }
#[derive(Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
struct Coordination { journal:String, operation:String, fingerprint:String, origin_lease:String, origin_scope:String, phase:OwnerPhase }
#[derive(Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
struct Entry { sha256:String, size_bytes:u64, leases:BTreeMap<String,Lease>, expired:bool, sequence:u64 }
#[derive(Default, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
struct Registry { version:u32, sequence:u64, entries:BTreeMap<String,Entry> }

fn text_id(value:&str)->bool { !value.is_empty() && value.len()<=512 && !value.chars().any(char::is_control) }
fn hex(value:&str, length:usize)->bool {value.len()==length && value.bytes().all(|b|b.is_ascii_digit() || (b'a'..=b'f').contains(&b))}
fn valid_path(path:&str)->bool {
    let Some((folder,name))=path.split_once('/') else {return false;};
    if name.contains('/') || name.len()>320 {return false;}
    match folder {
        "uploads"=>name.split_once('.').is_some_and(|(token,ext)|hex(token,32) && (1..=10).contains(&ext.len()) && ext.bytes().all(|b|b.is_ascii_lowercase() || b.is_ascii_digit())),
        "artifacts"=>name.strip_prefix("speech-").and_then(|s|s.split_once('.')).is_some_and(|(token,ext)|hex(token,32) && matches!(ext,"wav"|"mp3"|"ogg"|"opus"|"m4a"|"aac"|"flac")),
        "deliveries"=>{
            if name.strip_prefix("att_").and_then(|s|s.strip_suffix(".bin")).is_some_and(|id|hex(id,32)) {return true;}
            let Some(stem)=name.strip_suffix(".bin") else {return false;};
            if let Some((kind,digest))=stem.split_once('-') {
                if matches!(kind,"meme"|"sticker"|"file"|"image") {return hex(digest,64);}
            }
            let Some((prefix,digest))=stem.rsplit_once('-') else {return false;};
            hex(digest,64) && (prefix.starts_with("remote-") || prefix.starts_with("server-"))
                && prefix.bytes().all(|b|b.is_ascii_alphanumeric() || matches!(b,b'-'|b'_'))
        },
        _=>false,
    }
}
fn process_token()->String {
    process_token_for(std::process::id())
}
fn process_token_for(pid:u32)->String {
    let start=fs::read_to_string(format!("/proc/{pid}/stat")).ok().and_then(|s|s.rsplit_once(") ").map(|(_,tail)|tail.split_whitespace().nth(19).unwrap_or("").to_owned())).unwrap_or_default();
    format!("{pid}:{start}")
}
fn coordinated_control(lease:&Lease)->Result<()> {
    if lease.coordination.is_some() && lease.process!=process_token() && alive(&lease.process) {return Err("mobile.payload_cache.busy".into());}
    Ok(())
}
fn alive(token:&str)->bool {
    if token==process_token() {return true;}
    #[cfg(unix)] {
        let Some((pid,start))=token.split_once(':') else {return true;};
        if !pid.bytes().all(|b|b.is_ascii_digit()) {return true;}
        match fs::read_to_string(format!("/proc/{pid}/stat")) {
            Ok(s)=>s.rsplit_once(") ").is_some_and(|(_,tail)|tail.split_whitespace().nth(19)==Some(start)),
            Err(error)=>error.kind()!=std::io::ErrorKind::NotFound,
        }
    }
    #[cfg(windows)] {
        let Some((pid,_))=token.split_once(':').and_then(|(pid,start)|pid.parse::<u32>().ok().map(|pid|(pid,start))) else {return true;};
        #[link(name="kernel32")] unsafe extern "system" {
            fn OpenProcess(access:u32,inherit:i32,pid:u32)->*mut std::ffi::c_void;
            fn GetExitCodeProcess(handle:*mut std::ffi::c_void,code:*mut u32)->i32;
            fn CloseHandle(handle:*mut std::ffi::c_void)->i32;
        }
        let handle=unsafe {OpenProcess(0x1000,0,pid)};
        if handle.is_null() {return false;}
        let mut code=259;let known=unsafe {GetExitCodeProcess(handle,&mut code)}!=0;let _=unsafe {CloseHandle(handle)};
        !known || code==259
    }
    #[cfg(not(any(unix,windows)))] { true }
}
struct DiskLock(File);
impl DiskLock {
    fn new(path:&Path)->Result<Self> {
        if fs::symlink_metadata(path).is_ok_and(|m|m.file_type().is_symlink()) {return Err(INVALID.into());}
        let file=OpenOptions::new().read(true).write(true).create(true).truncate(false).open(path).map_err(|_|INVALID)?;
        #[cfg(unix)] {
            use std::os::fd::AsRawFd;
            unsafe extern "C" { fn flock(fd:i32, operation:i32)->i32; }
            if unsafe {flock(file.as_raw_fd(),2)}!=0 {return Err("mobile.payload_cache.busy".into());}
        }
        #[cfg(windows)] {
            use std::os::windows::io::AsRawHandle;
            #[link(name="kernel32")] unsafe extern "system" {fn LockFile(file:*mut std::ffi::c_void,low:u32,high:u32,length_low:u32,length_high:u32)->i32;}
            let mut locked=false;
            for _ in 0..100 {
                if unsafe {LockFile(file.as_raw_handle(),0,0,u32::MAX,u32::MAX)}!=0 {locked=true;break;}
                std::thread::sleep(std::time::Duration::from_millis(10));
            }
            if !locked {return Err("mobile.payload_cache.busy".into());}
        }
        Ok(Self(file))
    }
}
impl Drop for DiskLock {
    fn drop(&mut self) {
        #[cfg(unix)] {use std::os::fd::AsRawFd;unsafe extern "C" {fn flock(fd:i32,operation:i32)->i32;}let _=unsafe {flock(self.0.as_raw_fd(),8)};}
        #[cfg(windows)] {use std::os::windows::io::AsRawHandle;#[link(name="kernel32")]unsafe extern "system" {fn UnlockFile(file:*mut std::ffi::c_void,low:u32,high:u32,length_low:u32,length_high:u32)->i32;}let _=unsafe {UnlockFile(self.0.as_raw_handle(),0,0,u32::MAX,u32::MAX)};}
    }
}
fn owned_file(root:&Path,relative:&str)->Result<PathBuf> {
    if !valid_path(relative) {return Err(INVALID.into());}
    if fs::symlink_metadata(root).is_ok_and(|m|m.file_type().is_symlink()) {return Err(INVALID.into());}
    let path=if relative.starts_with("artifacts/") {root.parent().ok_or(INVALID)?.join(relative)} else {root.join(relative)};
    if fs::symlink_metadata(path.parent().ok_or(INVALID)?).is_ok_and(|m|!m.is_dir() || m.file_type().is_symlink()) {return Err(INVALID.into());}
    if let Ok(info)=fs::symlink_metadata(&path) {
        if !info.is_file() || info.file_type().is_symlink() {return Err(INVALID.into());}
        #[cfg(unix)] {use std::os::unix::fs::MetadataExt;if info.nlink()!=1 {return Err(INVALID.into());}}
    }
    Ok(path)
}
fn verified(path:&Path,entry:&Entry)->Result<()> {
    let mut options=OpenOptions::new();options.read(true);
    #[cfg(unix)] {use std::os::unix::fs::OpenOptionsExt;options.custom_flags(0x20000);}
    let file=options.open(path).map_err(|e|if e.kind()==std::io::ErrorKind::NotFound {EXPIRED} else {INVALID})?;
    let before=file.metadata().map_err(|_|INVALID)?;
    if !before.is_file() || before.len()!=entry.size_bytes {return Err("transfer.integrity".into());}
    let mut digest=Sha256::new();let mut reader=file.take(entry.size_bytes+1);let mut buffer=[0u8;65536];let mut size=0u64;
    loop {let n=reader.read(&mut buffer).map_err(|_|INVALID)?;if n==0 {break;}size+=n as u64;digest.update(&buffer[..n]);}
    if size!=entry.size_bytes || format!("{:x}",digest.finalize())!=entry.sha256 {return Err("transfer.integrity".into());}
    Ok(())
}
pub(crate) fn staging_path(path:&Path)->Result<PathBuf> {
    let name=path.file_name().and_then(|s|s.to_str()).ok_or(INVALID)?;
    Ok(path.with_file_name(format!(".yichen-delivery-{}",&format!("{:x}",Sha256::digest(name.as_bytes()))[..32])))
}
fn save(directory:&Path,registry:&Registry)->Result<()> {
    let bytes=serde_json::to_vec(registry).map_err(|_|INVALID)?;
    if bytes.len()>8*1024*1024 {return Err("mobile.payload_cache.capacity".into());}
    let temporary=directory.join("state.next");
    let mut file=OpenOptions::new().write(true).create_new(true).open(&temporary).map_err(|_|INVALID)?;
    let result=(|| {file.write_all(&bytes).map_err(|_|INVALID)?;file.sync_all().map_err(|_|INVALID)?;drop(file);
        fs::rename(&temporary,directory.join("state.json")).map_err(|_|INVALID)?;
        #[cfg(unix)] {File::open(directory).and_then(|f|f.sync_all()).map_err(|_|INVALID)?;}
        Ok(())})();
    if result.is_err() {let _=fs::remove_file(temporary);}result
}
fn cleanup_state_parts(directory:&Path)->Result<()> {
    // The caller holds both registry locks. Only this implementation's metadata stages are eligible.
    for entry in fs::read_dir(directory).map_err(|_|INVALID)? {
        let entry=entry.map_err(|_|INVALID)?;let name=entry.file_name();let Some(name)=name.to_str() else {continue;};
        let owned=name=="state.next" || name.strip_prefix("state-").and_then(|s|s.strip_suffix(".part")).is_some_and(|id|hex(id,32));
        if !owned {continue;}
        let info=fs::symlink_metadata(entry.path()).map_err(|_|INVALID)?;
        if !info.is_file() || info.file_type().is_symlink() || info.len()>8*1024*1024 {return Err(INVALID.into());}
        #[cfg(unix)] {use std::os::unix::fs::MetadataExt;if info.nlink()!=1 {return Err(INVALID.into());}}
        fs::remove_file(entry.path()).map_err(|_|INVALID)?;
    }
    Ok(())
}
fn compact_cached(entry:&mut Entry) {
    if let Some(keep)=entry.leases.iter().find(|(_,l)|l.state=="cached").map(|(id,_)|id.clone()) {
        entry.leases.retain(|id,l|l.state!="cached" || id==&keep);
    }
}
fn cleanup_payload_stage(path:&Path)->Result<()> {
    let staged=staging_path(path)?;
    if let Ok(info)=fs::symlink_metadata(&staged) {
        if !info.is_file() || info.file_type().is_symlink() {return Err(INVALID.into());}
        #[cfg(unix)] {use std::os::unix::fs::MetadataExt;if info.nlink()!=1 {return Err(INVALID.into());}}
        fs::remove_file(staged).map_err(|_|INVALID)?;
    }
    Ok(())
}
fn collect(root:&Path,registry:&mut Registry)->Result<bool> {
    let mut changed=false;
    // Reuse the existing conversation attachment cache budget, never evict a live business lease.
    let mut cached=registry.entries.iter().filter(|(_,e)|!e.expired && !e.leases.is_empty() && e.leases.values().all(|l|l.state=="cached"))
        .map(|(p,e)|(e.sequence,p.clone(),e.size_bytes)).collect::<Vec<_>>();
    cached.sort();let mut count=cached.len();let mut bytes=cached.iter().map(|(_,_,size)|*size).sum::<u64>();
    for (_,path,size) in cached {if count<=128 && bytes<=1024*1024*1024 {break;}registry.entries.get_mut(&path).ok_or(INVALID)?.leases.clear();count-=1;bytes=bytes.saturating_sub(size);changed=true;}
    for (relative,entry) in &mut registry.entries {
        if entry.expired || !entry.leases.is_empty() {continue;}
        let path=owned_file(root,relative)?;
        if path.exists() {if !entry.sha256.is_empty() {verified(&path,entry)?;}fs::remove_file(&path).map_err(|_|INVALID)?;}
        if relative.starts_with("deliveries/") {cleanup_payload_stage(&path)?;}
        entry.expired=true;
        changed=true;
    }
    let mut expired=registry.entries.iter().filter(|(_,e)|e.expired).map(|(p,e)|(e.sequence,p.clone())).collect::<Vec<_>>();
    expired.sort();let excess=expired.len().saturating_sub(MAX_TOMBSTONES);
    for (_,path) in expired.into_iter().take(excess) {registry.entries.remove(&path);}
    Ok(changed || excess!=0)
}
pub(crate) fn request(root:&Path,command:Command)->Result<Value> {
    static GATE:OnceLock<Mutex<()>>=OnceLock::new();
    let _gate=GATE.get_or_init(||Mutex::new(())).lock().map_err(|_|INVALID)?;
    fs::create_dir_all(root).map_err(|_|INVALID)?;
    let directory=root.join(".payload-cache-v1");
    if fs::symlink_metadata(&directory).is_ok_and(|m|!m.is_dir() || m.file_type().is_symlink()) {return Err(INVALID.into());}
    fs::create_dir_all(&directory).map_err(|_|INVALID)?;let _disk=DiskLock::new(&directory.join("lock"))?;
    cleanup_state_parts(&directory)?;
    let state=directory.join("state.json");
    if fs::symlink_metadata(&state).is_ok_and(|m|!m.is_file() || m.file_type().is_symlink()) {return Err(INVALID.into());}
    let mut registry=match fs::read(&state) {Ok(bytes) if bytes.len()<=8*1024*1024=>serde_json::from_slice::<Registry>(&bytes).map_err(|_|INVALID)?,Ok(_)=>return Err(INVALID.into()),Err(e) if e.kind()==std::io::ErrorKind::NotFound=>Registry {version:1,..Registry::default()},Err(_)=>return Err(INVALID.into())};
    if registry.version!=1 || registry.entries.len()>MAX_RECORDS || registry.entries.iter().any(|(p,e)|!valid_path(p) || !(hex(&e.sha256,64) || e.sha256.is_empty() && (e.expired || e.leases.values().all(|l|l.state=="writing"))) || e.size_bytes>1024*1024*1024) {return Err(INVALID.into());}
    let mut dirty=!matches!(&command,Command::Inspect {..}|Command::Owners {..}|Command::RequireServerImage {..}
        |Command::RequirePersonalImage {..}|Command::RequireGuestRunImage {..});
    // A writing lease cannot have escaped to a business caller. Handoff leases are never guessed away.
    let mut processes=BTreeMap::new();
    for (relative,entry) in &mut registry.entries {
        let mut orphaned=false;
        let count=entry.leases.len();
        entry.leases.retain(|id,l| {
            let live=*processes.entry(l.process.clone()).or_insert_with(||alive(&l.process));
            if !live && l.state=="cached" {return false;}
            let speech_writer=relative.starts_with("artifacts/speech-") && (id.starts_with("speech:") || id.starts_with("speech-run:"));
            let abandoned=!live && l.coordination.is_none() && !speech_writer && (l.state=="writing" || id.starts_with("draft:") || id.starts_with("prepared:"));
            orphaned|=abandoned;!abandoned
        });
        dirty|=count!=entry.leases.len();
        if orphaned && !entry.leases.values().any(|l|l.state=="writing") {
            let path=owned_file(root,relative)?;
            if relative.starts_with("deliveries/") {cleanup_payload_stage(&path)?;}
            if entry.leases.is_empty() {
                if path.exists() {fs::remove_file(path).map_err(|_|INVALID)?;}
                entry.expired=true;
            }
        }
    }
    let mut inspected=None;
    let mut result=match command {
        Command::Reserve {path,sha256,size_bytes,lease,scope}=>{
            if sha256.as_ref().is_some_and(|s|!hex(s,64)) || size_bytes.is_some_and(|s|s>1024*1024*1024) || sha256.is_some()!=size_bytes.is_some()
                || sha256.is_none() && !(path.starts_with("uploads/") || path.starts_with("deliveries/att_") || path.starts_with("artifacts/")) || !text_id(&lease) || !text_id(&scope) {return Err(INVALID.into());}
            let sha256=sha256.unwrap_or_default();let size_bytes=size_bytes.unwrap_or_default();
            let target=owned_file(root,&path)?;
            if !registry.entries.contains_key(&path) && target.exists() {json!({"tracked":false})}
            else {
                if !registry.entries.contains_key(&path) && registry.entries.len()>=MAX_RECORDS {return Err("mobile.payload_cache.capacity".into());}
                registry.sequence=registry.sequence.checked_add(1).ok_or(INVALID)?;
                let sequence=registry.sequence;
                let entry=registry.entries.entry(path).or_insert_with(||Entry {sha256:sha256.clone(),size_bytes,leases:BTreeMap::new(),expired:false,sequence});
                if entry.sha256!=sha256 || entry.size_bytes!=size_bytes {return Err("transfer.integrity".into());}
                if entry.leases.get(&lease).is_some_and(|l|l.scope!=scope) {return Err(INVALID.into());}
                entry.expired=false;entry.leases.entry(lease).or_insert(Lease {scope,state:"writing".into(),process:process_token(),closed:false,coordination:None});
                json!({"tracked":true})
            }
        },
        Command::Commit {path,lease,sha256,size_bytes}=>{
            let target=owned_file(root,&path)?;
            if let Some(entry)=registry.entries.get_mut(&path) {
                if entry.leases.contains_key(&lease) {
                    if let (Some(digest),Some(size))=(sha256,size_bytes) {
                        if !hex(&digest,64) || size>1024*1024*1024 || !entry.sha256.is_empty() && (entry.sha256!=digest || entry.size_bytes!=size) {return Err(INVALID.into());}
                        entry.sha256=digest;entry.size_bytes=size;
                    }
                    if entry.sha256.is_empty() {return Err(INVALID.into());}
                    verified(&target,entry)?;entry.leases.get_mut(&lease).ok_or(INVALID)?.state="protected".into();
                }
            }
            json!({"ok":true})
        },
        Command::Publish {path,lease,source_path,source_lease,sha256,size_bytes}=>{
            if !source_path.starts_with("uploads/") || !source_lease.starts_with("writing:") || !hex(&sha256,64) || size_bytes>32*1024*1024 {return Err(INVALID.into());}
            let source=owned_file(root,&source_path)?;let target=owned_file(root,&path)?;
            if !registry.entries.get(&source_path).and_then(|e|e.leases.get(&source_lease)).is_some_and(|l|l.state=="writing" && l.process==process_token()) {return Err(INVALID.into());}
            let expected=Entry {sha256,size_bytes,leases:BTreeMap::new(),expired:false,sequence:0};
            if let Some(entry)=registry.entries.get(&path) {
                if entry.sha256!=expected.sha256 || entry.size_bytes!=expected.size_bytes || !entry.leases.contains_key(&lease) {return Err(INVALID.into());}
            } else if !target.is_file() {return Err(INVALID.into());}
            if target.exists() {verified(&target,&expected)?;}
            else {
                let staged=staging_path(&target)?;
                let mut output=OpenOptions::new().write(true).create_new(true).open(&staged).map_err(|_|"mobile.payload_cache.busy")?;
                let result=(|| {
                    let input=File::open(&source).map_err(|_|INVALID)?;
                    std::io::copy(&mut input.take(size_bytes+1),&mut output).map_err(|_|INVALID)?;output.sync_all().map_err(|_|INVALID)?;drop(output);
                    verified(&staged,&expected)?;
                    match yichen_android_file_publisher::publish_no_replace(&staged,&target) {
                        Ok(())=>Ok(()),
                        Err(yichen_android_file_publisher::PublishError::TargetExists)=>verified(&target,&expected),
                        Err(_)=>Err(INVALID.into()),
                    }
                })();
                // This branch alone created this stage. A failed create_new never reaches cleanup.
                let _=fs::remove_file(&staged);result?;
            }
            json!({"ok":true})
        },
        Command::Bind {path,lease,next_lease,scope}=>{
            if !text_id(&next_lease) || !text_id(&scope) {return Err(INVALID.into());}
            owned_file(root,&path)?;
            if let Some(entry)=registry.entries.get_mut(&path) {
                if let Some(previous)=entry.leases.remove(&lease) {
                    coordinated_control(&previous)?;
                    if previous.state=="writing" {return Err(INVALID.into());}
                    let closed=previous.closed && previous.scope==scope;
                    entry.leases.insert(next_lease,Lease {scope,state:"protected".into(),process:process_token(),closed,coordination:previous.coordination});
                }
            }
            json!({"ok":true})
        },
        Command::RetainImageDraft {scope,media_id,sha256,size_bytes}=>{
            if !scope.starts_with("personal:") || !text_id(&scope) || !hex(&media_id,32) || !hex(&sha256,64) {return Err(INVALID.into());}
            let path=format!("deliveries/image-{sha256}.bin");
            owned_file(root,&path)?;
            let entry=registry.entries.get_mut(&path).filter(|entry|!entry.expired && entry.sha256==sha256 && entry.size_bytes==size_bytes).ok_or(INVALID)?;
            let next=format!("image-draft:{media_id}");
            if entry.leases.contains_key(&next) {return Err(INVALID.into());}
            let previous=entry.leases.remove(&format!("prepared:{media_id}")).filter(|lease|
                !lease.closed && lease.state=="protected" && lease.coordination.is_none() && lease.process==process_token()).ok_or(INVALID)?;
            if !previous.scope.starts_with("picker:") {return Err(INVALID.into());}
            entry.leases.insert(next,Lease {scope,state:"protected".into(),process:process_token(),closed:false,coordination:None});
            json!({"ok":true})
        },
        Command::Coordinate {path,lease,next_lease,scope,journal,operation,fingerprint}=>{
            let id=next_lease.rsplit(':').next().unwrap_or("");
            let image_draft=lease==format!("image-draft:{id}") && scope.starts_with("personal:") && path.starts_with("deliveries/image-");
            let origin=lease==format!("draft:{id}") || lease==format!("remote-draft:{id}") || lease==format!("prepared:{id}") || image_draft;
            let namespace=(scope.starts_with("personal:") && journal.starts_with("personal:")) || (scope.starts_with("server:") && journal.starts_with("server:"));
            let remote=path.starts_with("deliveries/") && origin && namespace && hex(id,32) && next_lease==format!("send:{operation}:{id}");
            let local=path.strip_prefix("uploads/").and_then(|s|s.split_once('.')).is_some_and(|(token,_)|
                hex(token,32) && lease==format!("handoff:{token}") && next_lease==format!("admission:{operation}"))
                && scope.starts_with("local:") && journal.starts_with("native_submission:native.interaction.main:");
            if !(remote || local) || !text_id(&scope) || !text_id(&journal) || !hex(&operation,32) || !hex(&fingerprint,64) {return Err(INVALID.into());}
            owned_file(root,&path)?;let mut coordinated=false;
            if let Some(entry)=registry.entries.get_mut(&path) {
                if let Some(existing)=entry.leases.get(&next_lease) {
                    if let Some(c)=&existing.coordination {
                        coordinated_control(existing)?;
                        if c.journal!=journal || c.operation!=operation || c.fingerprint!=fingerprint {return Err(INVALID.into());}
                        coordinated=true;
                    }
                } else if let Some(origin)=entry.leases.remove(&lease) {
                    if origin.state=="writing" || origin.coordination.is_some() {return Err(INVALID.into());}
                    if image_draft && (origin.closed || origin.scope!=scope) {return Err(INVALID.into());}
                    if origin.process!=process_token() && alive(&origin.process) {return Err("mobile.payload_cache.busy".into());}
                    let coordination=Coordination {journal,operation,fingerprint,origin_lease:lease,origin_scope:origin.scope,phase:OwnerPhase::Preparing};
                    entry.leases.insert(next_lease,Lease {scope,state:"protected".into(),process:process_token(),closed:false,coordination:Some(coordination)});
                    coordinated=true;
                }
            }
            json!({"coordinated":coordinated})
        },
        Command::Advance {lease,phase}=>{
            for entry in registry.entries.values_mut() {if let Some(l)=entry.leases.get_mut(&lease) {coordinated_control(l)?;if let Some(c)=l.coordination.as_mut() {
                let allowed=match phase {
                    OwnerPhase::Preparing=>false,
                    OwnerPhase::Durable=>true,
                    OwnerPhase::EffectStarted=>matches!(c.phase,OwnerPhase::Durable|OwnerPhase::EffectStarted|OwnerPhase::EffectComplete),
                    OwnerPhase::EffectComplete=>matches!(c.phase,OwnerPhase::EffectStarted|OwnerPhase::EffectComplete),
                };
                if !allowed {return Err(INVALID.into());}
                if matches!(phase,OwnerPhase::EffectComplete) || matches!((c.phase,phase),(OwnerPhase::Preparing,OwnerPhase::Durable)|(OwnerPhase::Durable,OwnerPhase::EffectStarted)) {c.phase=phase;}
            }}}
            json!({"ok":true})
        },
        Command::Abort {lease,keep_origin}=>{
            for entry in registry.entries.values_mut() {
                let Some(l)=entry.leases.get(&lease) else {continue;};let Some(c)=l.coordination.clone() else {continue;};
                coordinated_control(l)?;
                if c.phase==OwnerPhase::EffectStarted {return Err("mobile.payload_cache.effect_uncertain".into());}
                let scope=l.scope.clone();entry.leases.remove(&lease);
                if keep_origin {
                    entry.leases.entry(c.origin_lease).or_insert(Lease {scope:c.origin_scope,state:"protected".into(),process:process_token(),closed:false,coordination:None});
                } else {
                    entry.leases.insert(lease.clone(),Lease {scope,state:"cached".into(),process:process_token(),closed:false,coordination:None});compact_cached(entry);
                }
            }
            json!({"ok":true})
        },
        Command::Settle {lease}=>{
            for entry in registry.entries.values_mut() {
                if let Some(value)=entry.leases.get_mut(&lease) {coordinated_control(value)?;if value.closed || value.state=="writing" {entry.leases.remove(&lease);} else {value.state="cached".into();value.coordination=None;}}
                // Cached history is not a reference count. One cache owner suffices for identical bytes.
                compact_cached(entry);
            }
            json!({"ok":true})
        },
        Command::Release {lease}=>{for entry in registry.entries.values_mut() {if let Some(value)=entry.leases.get(&lease) {coordinated_control(value)?;}entry.leases.remove(&lease);}json!({"ok":true})},
        Command::CloseScope {scope}=>{for entry in registry.entries.values_mut() {entry.leases.retain(|_,l| {if l.scope!=scope {return true;}l.closed=true;l.state!="cached"});}json!({"ok":true})},
        Command::RequireServerImage {path,journal,operation,media_id,sha256,size_bytes}=>{
            if path!=format!("deliveries/image-{sha256}.bin") || !hex(&operation,32) || !hex(&media_id,32) {return Err(INVALID.into());}
            let entry=registry.entries.get(&path).filter(|entry|!entry.expired && entry.sha256==sha256 && entry.size_bytes==size_bytes).ok_or(INVALID)?;
            let lease=entry.leases.get(&format!("send:{operation}:{media_id}")).ok_or(INVALID)?;
            let bound=lease.coordination.as_ref().ok_or(INVALID)?;
            if lease.closed || !lease.scope.starts_with("server:") || bound.journal!=journal || bound.operation!=operation
                || bound.origin_lease!=format!("prepared:{media_id}") || !matches!(bound.phase,OwnerPhase::EffectStarted|OwnerPhase::EffectComplete) {
                return Err(INVALID.into());
            }
            coordinated_control(lease)?;
            json!({"ok":true})
        },
        Command::RequirePersonalImage {scope,journal,operation,fingerprint,media_id,sha256,size_bytes}=>{
            if !scope.starts_with("personal:") || !journal.starts_with("personal:") || !hex(&sha256,64)
                || !hex(&operation,32) || !hex(&fingerprint,64) || !hex(&media_id,32) {return Err(INVALID.into());}
            let entry=registry.entries.get(&format!("deliveries/image-{sha256}.bin")).filter(|entry|
                !entry.expired && entry.sha256==sha256 && entry.size_bytes==size_bytes).ok_or(INVALID)?;
            let lease=entry.leases.get(&format!("send:{operation}:{media_id}")).ok_or(INVALID)?;
            let bound=lease.coordination.as_ref().ok_or(INVALID)?;
            if lease.closed || lease.scope!=scope || bound.origin_scope!=scope || bound.journal!=journal ||
                bound.operation!=operation || bound.fingerprint!=fingerprint || bound.origin_lease!=format!("image-draft:{media_id}") ||
                !matches!(bound.phase,OwnerPhase::EffectStarted|OwnerPhase::EffectComplete) {return Err(INVALID.into());}
            coordinated_control(lease)?;
            json!({"ok":true})
        },
        Command::RequireGuestRunImage {scope,run_id,sha256,size_bytes}=>{
            if !scope.starts_with("local:server-guest:") || !hex(&sha256,64)
                || !run_id.strip_prefix("run_").is_some_and(|id|hex(id,32)) {return Err(INVALID.into());}
            let path=format!("deliveries/file-{sha256}.bin");
            owned_file(root,&path)?;
            let entry=registry.entries.get(&path).filter(|entry|
                !entry.expired && entry.sha256==sha256 && entry.size_bytes==size_bytes).ok_or(INVALID)?;
            let lease=entry.leases.get(&format!("run:{run_id}")).ok_or(INVALID)?;
            if lease.closed || lease.scope!=scope || lease.state!="protected"
                || lease.coordination.is_some() || lease.process!=process_token() {return Err(INVALID.into());}
            json!({"ok":true})
        },
        Command::Inspect {path}=>{
            let target=owned_file(root,&path)?;let known=registry.entries.contains_key(&path);let available=target.is_file();
            inspected=Some(path);
            json!({"known":known,"available":available,"expired":known && !available})
        },
        Command::Owners {after,limit}=>{
            if limit==0 || limit>128 {return Err(INVALID.into());}
            let limit=limit as usize;
            let ids=registry.entries.values().flat_map(|e|e.leases.keys().map(String::as_str))
                .filter(|&id|after.as_deref().is_none_or(|a|id>a)).collect::<BTreeSet<_>>();
            let ids=ids.into_iter().take(limit+1).collect::<Vec<_>>();
            let next=(ids.len()>limit).then(||ids[limit-1]);
            // Preserve lexical lease and path order. Collect paths only for
            // the selected page, without rescanning all entries for each ID.
            let mut page=ids.iter().take(limit).map(|&id|(id,Vec::new())).collect::<BTreeMap<_,_>>();
            for (path,entry) in &registry.entries {
                for (id,lease) in &entry.leases {
                    if let Some(items)=page.get_mut(id.as_str()) {items.push((path,entry,lease));}
                }
            }
            let owners=page.into_iter().filter_map(|(id,items)| {
                let (_,_,value)=*items.first()?;
                let paths=items.into_iter().map(|(path,e,_)|json!({"path":path,"sha256":e.sha256,"size_bytes":e.size_bytes})).collect::<Vec<_>>();
                Some(json!({"lease":id,"scope":value.scope,"state":value.state,"paths":paths,"coordination":value.coordination}))
            }).collect::<Vec<_>>();
            json!({"owners":owners,"next":next})
        },
    };
    dirty|=collect(root,&mut registry)?;
    if let Some(path)=inspected {
        let known=registry.entries.contains_key(&path);let available=owned_file(root,&path)?.is_file();
        result=json!({"known":known,"available":available,"expired":known && !available});
    }
    if dirty {save(&directory,&registry)?;}
    Ok(result)
}

pub(crate) fn expired(root:&Path,path:&Path)->bool {
    let Some(relative)=path.strip_prefix(root).ok().and_then(|p|p.to_str()).map(|p|p.replace('\\',"/")) else {return false;};
    request(root,Command::Inspect {path:relative}).ok().is_some_and(|v|v["expired"]==true)
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn strict_owned_names_never_accept_paths_or_unrelated_documents() {
        assert!(valid_path(&format!("uploads/{}.png","a".repeat(32))));
        assert!(valid_path(&format!("deliveries/meme-{}.bin","a".repeat(64))));
        for path in ["uploads/../old.png","../uploads/x.bin","deliveries/old-user.bin","uploads/a/b.png","deliveries/.hidden.bin"] {assert!(!valid_path(path));}
    }
    #[test]
    fn guest_run_image_proof_rejects_other_run_scope_staged_and_private_cache_entries() {
        let root=std::env::temp_dir().join(format!("guest-run-image-{}",yichen_interconnect::client::random_hex::<16>().unwrap()));
        fs::create_dir_all(root.join("deliveries")).unwrap();
        let bytes=b"synthetic-image-snapshot";
        let sha256=format!("{:x}",Sha256::digest(bytes));
        let path=format!("deliveries/file-{sha256}.bin");
        let meme=format!("deliveries/meme-{sha256}.bin");
        let run_id=format!("run_{}","a".repeat(32));
        let other_run=format!("run_{}","b".repeat(32));
        let lease=format!("run:{run_id}");
        let scope=format!("local:server-guest:{}:direct:{}","b".repeat(64),"e".repeat(32));
        let require=|run:&str,scope:&str,size_bytes:u64|Command::RequireGuestRunImage {
            scope:scope.into(),run_id:run.into(),sha256:sha256.clone(),size_bytes,
        };
        let reserve=|path:&str|Command::Reserve {path:path.into(),lease:lease.clone(),scope:scope.clone(),
            sha256:Some(sha256.clone()),size_bytes:Some(bytes.len() as u64)};
        let commit=|path:&str|Command::Commit {path:path.into(),lease:lease.clone(),sha256:None,size_bytes:None};
        // Even a byte-identical private media entry with the same Run is not an approved generated PNG.
        request(&root,reserve(&meme)).unwrap();fs::write(root.join(&meme),bytes).unwrap();
        request(&root,commit(&meme)).unwrap();
        assert!(request(&root,require(&run_id,&scope,bytes.len() as u64)).is_err());
        request(&root,reserve(&path)).unwrap();fs::write(root.join(&path),bytes).unwrap();
        assert!(request(&root,require(&run_id,&scope,bytes.len() as u64)).is_err());
        request(&root,commit(&path)).unwrap();
        assert!(request(&root,require(&run_id,&scope,bytes.len() as u64)).is_ok());
        assert!(request(&root,require(&other_run,&scope,bytes.len() as u64)).is_err());
        assert!(request(&root,require(&run_id,&scope.replace(":direct:",":group:"),bytes.len() as u64)).is_err());
        assert!(request(&root,require(&run_id,&scope,0)).is_err());
        assert!(serde_json::from_value::<Command>(json!({"action":"require_guest_run_image","scope":scope,
            "run_id":run_id,"sha256":sha256,"size_bytes":bytes.len()})).is_err());
        request(&root,Command::CloseScope {scope:scope.clone()}).unwrap();
        assert!(request(&root,require(&run_id,&scope,bytes.len() as u64)).is_err());
        fs::remove_dir_all(root).unwrap();
    }
    #[test]
    fn shared_sha_protected_owner_survives_other_scope_and_tombstone_is_exact() {
        let root=std::env::temp_dir().join(format!("payload-leases-{}",yichen_interconnect::client::random_hex::<16>().unwrap()));
        fs::create_dir_all(root.join("deliveries")).unwrap();let path=format!("deliveries/meme-{}.bin",format!("{:x}",Sha256::digest(b"bytes")));
        let reserve=|lease:&str,scope:&str|Command::Reserve {path:path.clone(),sha256:Some(format!("{:x}",Sha256::digest(b"bytes"))),size_bytes:Some(5),lease:lease.into(),scope:scope.into()};
        request(&root,reserve("run:one","local:one")).unwrap();fs::write(root.join(&path),b"bytes").unwrap();request(&root,Command::Commit {path:path.clone(),lease:"run:one".into(),sha256:None,size_bytes:None}).unwrap();
        request(&root,reserve("run:two","local:two")).unwrap();request(&root,Command::Commit {path:path.clone(),lease:"run:two".into(),sha256:None,size_bytes:None}).unwrap();
        request(&root,Command::Settle {lease:"run:one".into()}).unwrap();request(&root,Command::CloseScope {scope:"local:one".into()}).unwrap();assert!(root.join(&path).exists());
        request(&root,Command::CloseScope {scope:"local:two".into()}).unwrap();assert!(root.join(&path).exists());request(&root,Command::Settle {lease:"run:two".into()}).unwrap();assert!(!root.join(&path).exists());
        assert!(expired(&root,&root.join(&path)));let old=root.join(format!("deliveries/sticker-{}.bin","b".repeat(64)));fs::write(&old,b"legacy").unwrap();
        assert_eq!(request(&root,Command::Reserve {path:old.strip_prefix(&root).unwrap().to_str().unwrap().replace('\\',"/"),sha256:Some("b".repeat(64)),size_bytes:Some(6),lease:"old".into(),scope:"old".into()}).unwrap()["tracked"],false);
        request(&root,Command::CloseScope {scope:"old".into()}).unwrap();assert_eq!(fs::read(old).unwrap(),b"legacy");
        for index in 0..300 {
            let id=format!("run:repeat:{index}");request(&root,reserve(&id,"repeat")).unwrap();
            if index==0 {fs::write(root.join(&path),b"bytes").unwrap();}
            request(&root,Command::Commit {path:path.clone(),lease:id.clone(),sha256:None,size_bytes:None}).unwrap();
            request(&root,Command::Settle {lease:id}).unwrap();
        }
        let owners=request(&root,Command::Owners {after:None,limit:128}).unwrap();assert_eq!(owners["owners"].as_array().unwrap().len(),1);
        fs::remove_dir_all(root).unwrap();
    }
    #[test]
    fn cold_open_collects_only_proven_dead_cache_and_unhanded_writer() {
        let root=std::env::temp_dir().join(format!("payload-cold-{}",yichen_interconnect::client::random_hex::<16>().unwrap()));
        fs::create_dir_all(root.join("uploads")).unwrap();
        let paths=(0..3).map(|i|format!("uploads/{i:032x}.bin")).collect::<Vec<_>>();
        for (index,path) in paths.iter().enumerate() {
            request(&root,Command::Reserve {path:path.clone(),sha256:None,size_bytes:None,lease:format!("handoff:{index}"),scope:"test".into()}).unwrap();
            fs::write(root.join(path),b"bytes").unwrap();
            if index<2 {request(&root,Command::Commit {path:path.clone(),lease:format!("handoff:{index}"),sha256:Some(format!("{:x}",Sha256::digest(b"bytes"))),size_bytes:Some(5)}).unwrap();}
        }
        request(&root,Command::Settle {lease:"handoff:0".into()}).unwrap();
        let directory=root.join(".payload-cache-v1");let mut state:Registry=serde_json::from_slice(&fs::read(directory.join("state.json")).unwrap()).unwrap();
        for entry in state.entries.values_mut() {for lease in entry.leases.values_mut() {lease.process="4294967295:dead".into();}}
        save(&directory,&state).unwrap();
        let availability=request(&root,Command::Inspect {path:paths[0].clone()}).unwrap();
        assert_eq!(availability["available"],false);assert_eq!(availability["expired"],true);
        assert!(!root.join(&paths[0]).exists());assert!(root.join(&paths[1]).exists());assert!(!root.join(&paths[2]).exists());
        let stored:Registry=serde_json::from_slice(&fs::read(directory.join("state.json")).unwrap()).unwrap();
        assert!(stored.entries[&paths[0]].expired && stored.entries[&paths[2]].expired);
        assert!(stored.entries[&paths[1]].leases.contains_key("handoff:1"));
        assert!(expired(&root,&root.join(&paths[0])));fs::remove_dir_all(root).unwrap();
    }
    #[test]
    fn read_only_empty_registry_and_paged_shared_owners_keep_original_contract() {
        let root=std::env::temp_dir().join(format!("payload-page-{}",yichen_interconnect::client::random_hex::<16>().unwrap()));
        let owners=|after:Option<&str>|request(&root,Command::Owners {after:after.map(str::to_owned),limit:1}).unwrap();
        assert_eq!(owners(None),json!({"owners":[],"next":null}));
        assert!(!root.join(".payload-cache-v1/state.json").exists());
        fs::create_dir_all(root.join("uploads")).unwrap();
        let paths=(0..4).map(|i|format!("uploads/{i:032x}.bin")).collect::<Vec<_>>();
        for (path,lease,scope) in [(3,"run:z","scope:z"),(2,"run:shared","scope:later"),
                (1,"run:shared","scope:first"),(0,"run:a","scope:a")] {
            request(&root,Command::Reserve {path:paths[path].clone(),lease:lease.into(),scope:scope.into(),
                sha256:None,size_bytes:None}).unwrap();
        }
        assert_eq!(owners(None)["next"],"run:a");
        let page=owners(Some("run:a"));
        assert_eq!(page["next"],"run:shared");
        assert_eq!(page["owners"][0]["scope"],"scope:first");
        assert_eq!(page["owners"][0]["paths"][0]["path"],paths[1]);
        assert_eq!(page["owners"][0]["paths"][1]["path"],paths[2]);
        let last=owners(Some("run:shared"));
        assert_eq!(last["owners"][0]["lease"],"run:z");assert_eq!(last["next"],Value::Null);
        fs::remove_dir_all(root).unwrap();
    }
    #[test]
    fn cache_budget_never_evicts_a_shared_protected_reference() {
        let root=std::env::temp_dir().join(format!("payload-budget-{}",yichen_interconnect::client::random_hex::<16>().unwrap()));
        fs::create_dir_all(root.join("deliveries")).unwrap();
        let mut registry=Registry {version:1,..Registry::default()};
        for index in 0..130 {
            let content=index.to_string();let digest=format!("{:x}",Sha256::digest(content.as_bytes()));let path=format!("deliveries/meme-{digest}.bin");
            fs::write(root.join(&path),content.as_bytes()).unwrap();
            let mut leases=BTreeMap::from([(format!("cache:{index}"),Lease {scope:"view".into(),state:"cached".into(),process:process_token(),closed:false,coordination:None})]);
            if index==0 {leases.insert("run:pending".into(),Lease {scope:"view".into(),state:"protected".into(),process:process_token(),closed:true,coordination:None});}
            registry.entries.insert(path,Entry {sha256:digest,size_bytes:content.len() as u64,leases,expired:false,sequence:index});
        }
        collect(&root,&mut registry).unwrap();
        assert_eq!(registry.entries.values().filter(|e|!e.expired).count(),129);
        assert!(registry.entries.values().any(|e|e.leases.contains_key("run:pending") && !e.expired));fs::remove_dir_all(root).unwrap();
    }
    #[test]
    fn managed_publish_never_overwrites_or_cleans_another_writer() {
        let root=std::env::temp_dir().join(format!("payload-publish-{}",yichen_interconnect::client::random_hex::<16>().unwrap()));
        fs::create_dir_all(root.join("uploads")).unwrap();fs::create_dir_all(root.join("deliveries")).unwrap();
        let source=format!("uploads/{}.bin","a".repeat(32));let lease="writing:fixture";
        request(&root,Command::Reserve {path:source.clone(),sha256:None,size_bytes:None,lease:lease.into(),scope:"picker".into()}).unwrap();
        fs::write(root.join(&source),b"bytes").unwrap();let sha=format!("{:x}",Sha256::digest(b"bytes"));let target=format!("deliveries/file-{sha}.bin");
        request(&root,Command::Reserve {path:target.clone(),sha256:Some(sha.clone()),size_bytes:Some(5),lease:"draft:fixture".into(),scope:"picker".into()}).unwrap();
        let publish=||Command::Publish {path:target.clone(),lease:"draft:fixture".into(),source_path:source.clone(),source_lease:lease.into(),sha256:sha.clone(),size_bytes:5};
        let staged=staging_path(&root.join(&target)).unwrap();fs::write(&staged,b"another-live-writer").unwrap();
        assert_eq!(request(&root,publish()).unwrap_err(),"mobile.payload_cache.busy");assert_eq!(fs::read(&staged).unwrap(),b"another-live-writer");assert!(!root.join(&target).exists());
        fs::remove_file(&staged).unwrap();request(&root,publish()).unwrap();request(&root,Command::Commit {path:target.clone(),lease:"draft:fixture".into(),sha256:None,size_bytes:None}).unwrap();
        assert_eq!(fs::read(root.join(&target)).unwrap(),b"bytes");assert!(!staged.exists());
        fs::write(root.join(&target),b"older-user-data").unwrap();assert_eq!(request(&root,publish()).unwrap_err(),"transfer.integrity");assert_eq!(fs::read(root.join(&target)).unwrap(),b"older-user-data");
        fs::remove_dir_all(root).unwrap();
    }
    #[test]
    fn interrupted_registry_parts_are_private_metadata_not_committed_authority() {
        let root=std::env::temp_dir().join(format!("payload-state-parts-{}",yichen_interconnect::client::random_hex::<16>().unwrap()));
        fs::create_dir_all(root.join("uploads")).unwrap();let path=format!("uploads/{}.bin","1".repeat(32));
        request(&root,Command::Reserve {path:path.clone(),sha256:None,size_bytes:None,lease:"run:protected".into(),scope:"local:test".into()}).unwrap();
        fs::write(root.join(&path),b"kept").unwrap();request(&root,Command::Commit {path:path.clone(),lease:"run:protected".into(),sha256:Some(format!("{:x}",Sha256::digest(b"kept"))),size_bytes:Some(4)}).unwrap();
        let metadata=root.join(".payload-cache-v1");let random=metadata.join(format!("state-{}.part","a".repeat(32)));
        fs::write(metadata.join("state.next"),b"interrupted next write").unwrap();fs::write(&random,b"partial former-format write").unwrap();
        let unrelated=metadata.join("not-a-registry-stage.part");fs::write(&unrelated,b"not owned").unwrap();
        let owners=request(&root,Command::Owners {after:None,limit:128}).unwrap();
        assert_eq!(owners["owners"][0]["lease"],"run:protected");assert_eq!(fs::read(root.join(&path)).unwrap(),b"kept");
        assert!(!metadata.join("state.next").exists() && !random.exists());assert_eq!(fs::read(unrelated).unwrap(),b"not owned");
        fs::remove_dir_all(root).unwrap();
    }
    #[test]
    fn state_stage_cleanup_waits_for_the_original_exclusive_writer() {
        let root=std::env::temp_dir().join(format!("payload-state-lock-{}",yichen_interconnect::client::random_hex::<16>().unwrap()));
        request(&root,Command::Owners {after:None,limit:128}).unwrap();let metadata=root.join(".payload-cache-v1");
        let writer=DiskLock::new(&metadata.join("lock")).unwrap();fs::write(metadata.join("state.next"),b"writer in progress").unwrap();
        let other=root.clone();let thread=std::thread::spawn(move ||request(&other,Command::Owners {after:None,limit:128}));
        std::thread::sleep(std::time::Duration::from_millis(50));assert!(metadata.join("state.next").exists());
        drop(writer);thread.join().unwrap().unwrap();assert!(!metadata.join("state.next").exists());fs::remove_dir_all(root).unwrap();
    }
    #[test]
    fn coordinated_send_rollback_never_infers_no_effect_after_upload_started() {
        let root=std::env::temp_dir().join(format!("payload-coordinate-{}",yichen_interconnect::client::random_hex::<16>().unwrap()));
        fs::create_dir_all(root.join("deliveries")).unwrap();let digest=format!("{:x}",Sha256::digest(b"bytes"));
        let path=format!("deliveries/sticker-{digest}.bin");let id="a".repeat(32);let operation="b".repeat(32);let origin=format!("prepared:{id}");let send=format!("send:{operation}:{id}");
        request(&root,Command::Reserve {path:path.clone(),sha256:Some(digest.clone()),size_bytes:Some(5),lease:origin.clone(),scope:origin.clone()}).unwrap();
        fs::write(root.join(&path),b"bytes").unwrap();request(&root,Command::Commit {path:path.clone(),lease:origin.clone(),sha256:None,size_bytes:None}).unwrap();
        let coordinate=||Command::Coordinate {path:path.clone(),lease:origin.clone(),next_lease:send.clone(),scope:"server:workspace:thread".into(),journal:"server:original".into(),operation:operation.clone(),fingerprint:"c".repeat(64)};
        request(&root,coordinate()).unwrap();let owners=request(&root,Command::Owners {after:None,limit:128}).unwrap();
        assert_eq!(owners["owners"][0]["coordination"]["phase"],"preparing");assert_eq!(owners["owners"][0]["paths"][0]["path"],path);
        request(&root,Command::Advance {lease:send.clone(),phase:OwnerPhase::Durable}).unwrap();request(&root,Command::Abort {lease:send.clone(),keep_origin:true}).unwrap();
        assert_eq!(request(&root,Command::Owners {after:None,limit:128}).unwrap()["owners"][0]["lease"],origin);
        request(&root,coordinate()).unwrap();request(&root,Command::Advance {lease:send.clone(),phase:OwnerPhase::Durable}).unwrap();
        request(&root,Command::Advance {lease:send.clone(),phase:OwnerPhase::EffectStarted}).unwrap();
        assert_eq!(request(&root,Command::Abort {lease:send.clone(),keep_origin:false}).unwrap_err(),"mobile.payload_cache.effect_uncertain");
        assert!(root.join(&path).exists());request(&root,Command::Advance {lease:send.clone(),phase:OwnerPhase::EffectComplete}).unwrap();
        request(&root,Command::Abort {lease:send,keep_origin:false}).unwrap();assert_eq!(request(&root,Command::Owners {after:None,limit:128}).unwrap()["owners"][0]["state"],"cached");
        fs::remove_dir_all(root).unwrap();
    }
    #[test]
    fn selected_server_image_requires_an_active_send_for_the_original_source() {
        let root=std::env::temp_dir().join(format!("server-image-lease-{}",yichen_interconnect::client::random_hex::<16>().unwrap()));
        fs::create_dir_all(root.join("deliveries")).unwrap();
        let digest=format!("{:x}",Sha256::digest(b"image"));
        let path=format!("deliveries/image-{digest}.bin");
        let id="1".repeat(32);
        let operation="2".repeat(32);
        let origin=format!("prepared:{id}");
        let send=format!("send:{operation}:{id}");
        let journal="server:original";
        let require=|journal:&str| Command::RequireServerImage {
            path:path.clone(),journal:journal.into(),operation:operation.clone(),media_id:id.clone(),sha256:digest.clone(),size_bytes:5,
        };
        let input=json!({"action":"require_server_image","path":path,"journal":journal,"operation":operation,
            "media_id":id,"sha256":digest,"size_bytes":5});
        assert!(serde_json::from_value::<Command>(input).is_err(),"the check is native only");
        assert!(request(&root,require(journal)).is_err());
        request(&root,Command::Reserve {path:path.clone(),sha256:Some(digest.clone()),size_bytes:Some(5),lease:origin.clone(),scope:"picker:hashed".into()}).unwrap();
        fs::write(root.join(&path),b"image").unwrap();
        request(&root,Command::Commit {path:path.clone(),lease:origin.clone(),sha256:None,size_bytes:None}).unwrap();
        assert!(request(&root,require(journal)).is_err(),"a cached picker result alone is not a send");
        request(&root,Command::Coordinate {path:path.clone(),lease:origin,next_lease:send.clone(),scope:"server:workspace:thread".into(),
            journal:journal.into(),operation:operation.clone(),fingerprint:"3".repeat(64)}).unwrap();
        request(&root,Command::Advance {lease:send.clone(),phase:OwnerPhase::Durable}).unwrap();
        assert!(request(&root,require(journal)).is_err());
        request(&root,Command::Advance {lease:send.clone(),phase:OwnerPhase::EffectStarted}).unwrap();
        assert_eq!(request(&root,require(journal)).unwrap()["ok"],true);
        assert!(request(&root,require("server:other-source")).is_err());
        fs::remove_dir_all(root).unwrap();
    }
    #[test]
    fn selected_personal_image_requires_original_conversation_fingerprint_and_effect_phase() {
        let root=std::env::temp_dir().join(format!("personal-image-lease-{}",yichen_interconnect::client::random_hex::<16>().unwrap()));
        fs::create_dir_all(root.join("deliveries")).unwrap();
        let sha256=format!("{:x}",Sha256::digest(b"original"));
        let path=format!("deliveries/image-{sha256}.bin");
        let media_id="1".repeat(32);
        let operation="2".repeat(32);
        let fingerprint="3".repeat(64);
        let journal=format!("personal:{}","4".repeat(64));
        let scope="personal:source:conversation";
        let origin=format!("prepared:{media_id}");
        let draft=format!("image-draft:{media_id}");
        let send=format!("send:{operation}:{media_id}");
        let requires=|scope:&str,journal:&str,fingerprint:&str| Command::RequirePersonalImage {
            scope:scope.into(),journal:journal.into(),operation:operation.clone(),fingerprint:fingerprint.into(),
            media_id:media_id.clone(),sha256:sha256.clone(),size_bytes:8,
        };
        request(&root,Command::Reserve {path:path.clone(),sha256:Some(sha256.clone()),size_bytes:Some(8),lease:origin.clone(),scope:"picker:hash".into()}).unwrap();
        fs::write(root.join(&path),b"original").unwrap();
        request(&root,Command::Commit {path:path.clone(),lease:origin,sha256:None,size_bytes:None}).unwrap();
        request(&root,Command::RetainImageDraft {scope:scope.into(),media_id:media_id.clone(),sha256:sha256.clone(),size_bytes:8}).unwrap();
        let coordinate=|scope:&str| Command::Coordinate {path:path.clone(),lease:draft.clone(),next_lease:send.clone(),scope:scope.into(),
            journal:journal.clone(),operation:operation.clone(),fingerprint:fingerprint.clone()};
        assert!(request(&root,coordinate("personal:wrong:conversation")).is_err());
        assert_eq!(request(&root,coordinate(scope)).unwrap()["coordinated"],true);
        request(&root,Command::Advance {lease:send.clone(),phase:OwnerPhase::Durable}).unwrap();
        assert!(request(&root,requires(scope,&journal,&fingerprint)).is_err());
        request(&root,Command::Advance {lease:send.clone(),phase:OwnerPhase::EffectStarted}).unwrap();
        assert_eq!(request(&root,requires(scope,&journal,&fingerprint)).unwrap()["ok"],true);
        assert!(request(&root,requires("personal:source:wrong",&journal,&fingerprint)).is_err());
        assert!(request(&root,requires(scope,"personal:wrong",&fingerprint)).is_err());
        assert!(request(&root,requires(scope,&journal,&"0".repeat(64))).is_err());
        assert!(request(&root,Command::RequireServerImage {path:path.clone(),journal:journal.clone(),operation:operation.clone(),media_id:media_id.clone(),sha256:sha256.clone(),size_bytes:8}).is_err());
        request(&root,Command::CloseScope {scope:scope.into()}).unwrap();
        assert!(request(&root,requires(scope,&journal,&fingerprint)).is_err());
        fs::remove_dir_all(root).unwrap();
    }
    #[test]
    fn voice_alias_is_fixed_to_the_same_runtime_artifacts_directory() {
        let runtime=std::env::temp_dir().join(format!("payload-voice-{}",yichen_interconnect::client::random_hex::<16>().unwrap()));
        let root=runtime.join("documents");fs::create_dir_all(runtime.join("artifacts")).unwrap();let path=format!("artifacts/speech-{}.wav","a".repeat(32));
        request(&root,Command::Reserve {path:path.clone(),sha256:None,size_bytes:None,lease:"run:voice".into(),scope:"local:voice".into()}).unwrap();
        assert_eq!(owned_file(&root,&path).unwrap(),runtime.join(&path));fs::write(runtime.join(&path),b"wav").unwrap();
        request(&root,Command::Commit {path,lease:"run:voice".into(),sha256:Some(format!("{:x}",Sha256::digest(b"wav"))),size_bytes:Some(3)}).unwrap();
        for invalid in ["artifacts/../uploads/file.wav","artifacts/provider-original.wav","artifacts/speech-other.wav"] {assert!(!valid_path(invalid));}
        fs::remove_dir_all(runtime).unwrap();
    }
    #[test]
    fn native_admission_coordinates_only_exact_owned_handoffs_and_retains_partial_run_binds() {
        let root=std::env::temp_dir().join(format!("payload-admission-{}",yichen_interconnect::client::random_hex::<16>().unwrap()));
        fs::create_dir_all(root.join("uploads")).unwrap();let operation="c".repeat(32);let admission=format!("admission:{operation}");
        let paths=["a".repeat(32),"b".repeat(32)].map(|id|format!("uploads/{id}.bin"));
        for path in &paths {
            let token=path.strip_prefix("uploads/").unwrap().split('.').next().unwrap();let lease=format!("handoff:{token}");
            request(&root,Command::Reserve {path:path.clone(),sha256:None,size_bytes:None,lease:lease.clone(),scope:"local:thread".into()}).unwrap();fs::write(root.join(path),b"data").unwrap();
            request(&root,Command::Commit {path:path.clone(),lease:lease.clone(),sha256:Some(format!("{:x}",Sha256::digest(b"data"))),size_bytes:Some(4)}).unwrap();
            let coordinate=|journal:&str|Command::Coordinate {path:path.clone(),lease:lease.clone(),next_lease:admission.clone(),scope:"local:thread".into(),journal:journal.into(),operation:operation.clone(),fingerprint:"d".repeat(64)};
            assert_eq!(request(&root,coordinate("personal:not-a-native-admission")).unwrap_err(),INVALID);
            request(&root,coordinate("native_submission:native.interaction.main:original-event")).unwrap();
        }
        assert_eq!(request(&root,Command::Owners {after:None,limit:128}).unwrap()["owners"][0]["paths"].as_array().unwrap().len(),2);
        request(&root,Command::Advance {lease:admission.clone(),phase:OwnerPhase::Durable}).unwrap();request(&root,Command::Advance {lease:admission.clone(),phase:OwnerPhase::EffectStarted}).unwrap();
        assert_eq!(request(&root,Command::Abort {lease:admission.clone(),keep_origin:false}).unwrap_err(),"mobile.payload_cache.effect_uncertain");
        request(&root,Command::Advance {lease:admission.clone(),phase:OwnerPhase::EffectComplete}).unwrap();
        request(&root,Command::Bind {path:paths[0].clone(),lease:admission.clone(),next_lease:"run:original-run".into(),scope:"local:thread".into()}).unwrap();
        let directory=root.join(".payload-cache-v1");let mut state:Registry=serde_json::from_slice(&fs::read(directory.join("state.json")).unwrap()).unwrap();
        for entry in state.entries.values_mut() {for lease in entry.leases.values_mut() {lease.process="4294967295:dead".into();}}save(&directory,&state).unwrap();
        let owners=request(&root,Command::Owners {after:None,limit:128}).unwrap();let remaining=owners["owners"].as_array().unwrap().iter().find(|owner|owner["lease"]==admission).unwrap();
        assert_eq!(remaining["paths"][0]["path"],paths[1]);assert_eq!(remaining["coordination"]["phase"],"effect_complete");
        assert!(paths.iter().all(|path|root.join(path).is_file()));fs::remove_dir_all(root).unwrap();
    }
    #[test]
    fn interrupted_speech_writer_requires_explicit_physical_settlement_not_main_process_death() {
        let runtime=std::env::temp_dir().join(format!("payload-speech-writer-{}",yichen_interconnect::client::random_hex::<16>().unwrap()));
        let root=runtime.join("documents");fs::create_dir_all(runtime.join("artifacts")).unwrap();fs::create_dir_all(root.join("deliveries")).unwrap();
        let path=format!("artifacts/speech-{}.wav","b".repeat(32));let lease="speech-run:original-run";
        request(&root,Command::Reserve {path:path.clone(),sha256:None,size_bytes:None,lease:lease.into(),scope:"local:thread".into()}).unwrap();fs::write(runtime.join(&path),b"partial wave").unwrap();
        let directory=root.join(".payload-cache-v1");let mut state:Registry=serde_json::from_slice(&fs::read(directory.join("state.json")).unwrap()).unwrap();
        state.entries.get_mut(&path).unwrap().leases.get_mut(lease).unwrap().process="4294967295:dead".into();save(&directory,&state).unwrap();
        assert_eq!(request(&root,Command::Owners {after:None,limit:128}).unwrap()["owners"][0]["state"],"writing");assert!(runtime.join(&path).exists());
        // This API call models the caller's existing run/response and physical speech-health guard.
        request(&root,Command::Settle {lease:lease.into()}).unwrap();assert!(!runtime.join(&path).exists());
        assert!(request(&root,Command::Owners {after:None,limit:128}).unwrap()["owners"].as_array().unwrap().is_empty());
        let draft=format!("deliveries/att_{}.bin","c".repeat(32));request(&root,Command::Reserve {path:draft.clone(),sha256:None,size_bytes:None,lease:"run:failed-draft".into(),scope:"local:thread".into()}).unwrap();
        let staged=staging_path(&root.join(&draft)).unwrap();fs::write(&staged,b"interrupted unpublished draft").unwrap();request(&root,Command::Settle {lease:"run:failed-draft".into()}).unwrap();
        assert!(!staged.exists());assert_eq!(request(&root,Command::Inspect {path:draft}).unwrap()["expired"],true);fs::remove_dir_all(runtime).unwrap();
    }
    #[test]
    #[ignore]
    fn coordinated_owner_process_fixture() {
        if std::env::var("YICHEN_CACHE_PROCESS_FIXTURE").as_deref()==Ok("1") {let mut byte=[0];let _=std::io::stdin().read(&mut byte);}
    }
    #[test]
    fn live_foreign_process_coordination_cannot_be_reclassified_as_an_unsubmitted_orphan() {
        use std::process::{Command as Process,Stdio};
        let mut child=Process::new(std::env::current_exe().unwrap()).args(["--exact","media_payload_cache::tests::coordinated_owner_process_fixture","--ignored"])
            .env("YICHEN_CACHE_PROCESS_FIXTURE","1").stdin(Stdio::piped()).stdout(Stdio::null()).spawn().unwrap();
        let root=std::env::temp_dir().join(format!("payload-live-owner-{}",yichen_interconnect::client::random_hex::<16>().unwrap()));fs::create_dir_all(root.join("deliveries")).unwrap();
        let digest=format!("{:x}",Sha256::digest(b"bytes"));let path=format!("deliveries/sticker-{digest}.bin");let id="1".repeat(32);let operation="2".repeat(32);let source=format!("prepared:{id}");let send=format!("send:{operation}:{id}");
        request(&root,Command::Reserve {path:path.clone(),sha256:Some(digest),size_bytes:Some(5),lease:source.clone(),scope:"prepared".into()}).unwrap();fs::write(root.join(&path),b"bytes").unwrap();
        request(&root,Command::Commit {path:path.clone(),lease:source.clone(),sha256:None,size_bytes:None}).unwrap();request(&root,Command::Coordinate {path:path.clone(),lease:source,next_lease:send.clone(),scope:"personal:workspace:thread".into(),journal:"personal:original".into(),operation,fingerprint:"3".repeat(64)}).unwrap();
        let directory=root.join(".payload-cache-v1");let mut state:Registry=serde_json::from_slice(&fs::read(directory.join("state.json")).unwrap()).unwrap();state.entries.get_mut(&path).unwrap().leases.get_mut(&send).unwrap().process=process_token_for(child.id());save(&directory,&state).unwrap();
        assert_eq!(request(&root,Command::Advance {lease:send.clone(),phase:OwnerPhase::Durable}).unwrap_err(),"mobile.payload_cache.busy");
        assert_eq!(request(&root,Command::Abort {lease:send.clone(),keep_origin:false}).unwrap_err(),"mobile.payload_cache.busy");
        assert_eq!(request(&root,Command::Settle {lease:send.clone()}).unwrap_err(),"mobile.payload_cache.busy");assert!(root.join(&path).exists());
        drop(child.stdin.take());assert!(child.wait().unwrap().success());request(&root,Command::Abort {lease:send,keep_origin:false}).unwrap();
        assert_eq!(request(&root,Command::Owners {after:None,limit:128}).unwrap()["owners"][0]["state"],"cached");fs::remove_dir_all(root).unwrap();
    }
}
