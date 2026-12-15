//! Explicitly enabled Server guest Relay, separate from the Human manifest.
use super::*;

const CAPABILITY: &str = "conversation.guest-media.v1";
const CONTENT_ID: &str = "server.conversation";
const CAPABILITIES: &str = "conversation.guest_media_capabilities_v1";
const REGISTER: &str = "conversation.guest_ai_register";
const PULL: &str = "conversation.guest_ai_pull";
const SOURCE: &str = "conversation.guest_media_source_v1";
const ACK: &str = "conversation.guest_ai_ack";
const PUBLISH: &str = "conversation.guest_media_publish_v1";
const RECEIPT: &str = "conversation.guest_media_receipt_v1";
const DENIED: &str = "remote.capability_forbidden";
// Local-only outcome, before sending a guest action. Never mapped from a server error.
const RENEWED: &str = "server.guest_authentication_renewed";
const RESPONSE: &str = "remote.capability_response_binding_invalid";
const UNKNOWN: &str = "server.message_effect_uncertain";

#[derive(Deserialize)]
#[serde(tag = "action", content = "arguments", deny_unknown_fields)]
pub(super) enum GuestCall {
    #[serde(rename = "conversation.guest_media_capabilities_v1")]
    Probe(Empty),
    #[serde(rename = "conversation.guest_ai_register")]
    Register(Register),
    #[serde(rename = "conversation.guest_ai_pull")]
    Pull(Empty),
    #[serde(rename = "conversation.guest_media_source_v1")]
    Source(Source),
    #[serde(rename = "conversation.guest_ai_ack")]
    Ack(Ack),
    #[serde(rename = "conversation.guest_media_publish_v1")]
    Publish(Publish),
    #[serde(rename = "conversation.guest_media_receipt_v1")]
    Receipt(Receipt),
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub(super) struct Empty {}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub(super) struct Register {
    mutation_id: String,
    display_name: String,
    avatar_data_url: Option<String>,
    enabled: bool,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub(super) struct Source {
    conversation_id: String,
    message_id: String,
    workspace_event_sequence: u64,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub(super) struct Ack {
    mutation_id: String,
    sequence: u64,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub(super) struct Publish {
    mutation_id: String,
    conversation_id: String,
    publication_id: String,
    text: String,
    content: ConversationContentV1,
    media_run: Option<MediaRun>,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct MediaRun {
    run_id: String,
    kind: GuestConversationKind,
}

#[derive(Deserialize)]
#[serde(rename_all = "snake_case")]
enum GuestConversationKind {
    Direct,
    Group,
}

impl MediaRun {
    fn scope(&self, identity: &OwnerIdentity, local: &str, conversation: &str) -> Result<String> {
        checked_hex(self.run_id.strip_prefix("run_").ok_or(INVALID)?,32)?;
        let key=identity.scope_key(local)?;
        let kind=match self.kind { GuestConversationKind::Direct=>"direct",GuestConversationKind::Group=>"group" };
        Ok(format!("local:server-guest:{key}:{kind}:{conversation}"))
    }
}

impl Publish {
    fn media_binding(&self, identity: &OwnerIdentity, actor: &ServerConversationGuestAiActor,
        media_ref: &ConversationMediaRefV1) -> ConversationMediaUploadBindingV1 {
        ConversationMediaUploadBindingV1 {version:1,
            scope:PdiRelayScopeV1::Server {server_id:identity.server_id.clone(),workspace_id:identity.workspace_id.clone()},
            conversation_id:self.conversation_id.clone(),media_ref:media_ref.clone(),
            publication:ConversationMediaPublicationV1::GuestReply {source_workspace_id:actor.source_workspace_id.clone(),
                actor_id:actor.actor_id.clone(),publication_id:self.publication_id.clone()}}
    }
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub(super) struct Receipt {
    conversation_id: String,
    publication_id: String,
    content_sha256: String,
}

fn checked_hex(value: &str, length: usize) -> Result<()> {
    (value.len() == length && value.bytes().all(|b| b.is_ascii_digit() || (b'a'..=b'f').contains(&b)))
        .then_some(()).ok_or(INVALID)
}

fn check_publication_id(value: &str) -> Result<()> {
    (!value.is_empty() && value.len() <= 256 && value.bytes().all(|b| b.is_ascii_graphic()))
        .then_some(()).ok_or(INVALID)
}

impl GuestCall {
    fn action(&self) -> &'static str {
        match self {
            Self::Probe(_) => CAPABILITIES, Self::Register(_) => REGISTER, Self::Pull(_) => PULL,
            Self::Source(_) => SOURCE, Self::Ack(_) => ACK, Self::Publish(_) => PUBLISH, Self::Receipt(_) => RECEIPT,
        }
    }

    pub(super) fn mutation_id(&self) -> Option<&str> {
        match self {
            Self::Register(v) => Some(&v.mutation_id), Self::Ack(v) => Some(&v.mutation_id),
            Self::Publish(v) => Some(&v.mutation_id), _ => None,
        }
    }
}

#[derive(Clone, PartialEq, Eq, Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
struct OwnerIdentity {
    server_id: String,
    workspace_id: String,
    member_id: String,
    person_id: String,
    device_id: String,
}

impl OwnerIdentity {
    fn capture(session: &RemoteAuthenticatedSession) -> Result<Self> {
        if session.kind != RemoteAuthenticatedSessionKind::ServerMember { return Err(DENIED); }
        Ok(Self {server_id:session.server_id.clone().ok_or(DENIED)?, workspace_id:session.workspace_id.clone(),
            member_id:session.member_id.clone().ok_or(DENIED)?, person_id:session.person_id.clone(),
            device_id:session.device_id.clone()})
    }

    fn scope_key(&self, local: &str) -> Result<String> {
        pdi_relay_canonical_sha256(&("android.server.guest.scope.v1",local,&self.server_id,
            &self.workspace_id,&self.member_id,&self.person_id,&self.device_id)).map_err(|_|INVALID)
    }
}

struct Delivery {
    incoming: ServerConversationGuestAiDelivery,
    content: Option<ConversationContentV1>,
    downloaded: BTreeSet<String>,
}

impl Delivery {
    fn complete(&self) -> bool {
        self.content.as_ref().is_some_and(|value| value.parts.iter().all(|part| match part {
            ConversationContentPartV1::Text {..} => true,
            ConversationContentPartV1::Attachment {part_id,..} => self.downloaded.contains(part_id),
        }))
    }
}

struct UnknownPublication {
    actor_id: String,
    conversation_id: String,
    mutation_id: String,
    content_sha256: String,
}

#[derive(Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
struct SavedRegistration {
    version: u8,
    owner: OwnerIdentity,
    source_workspace_id: String,
    actor: ServerConversationGuestAiActor,
    watermark: u64,
}

fn registration_path(owner: &Owner, identity: &OwnerIdentity) -> Result<PathBuf> {
    let digest=pdi_relay_canonical_sha256(&("android.server-guest-registration.v1",identity,&owner.scope.personal_workspace_id))
        .map_err(|_|INVALID)?;
    Ok(owner.scope.metadata_dir.join(format!("guest-{digest}.json")))
}

fn load_registration(owner: &Owner, identity: &OwnerIdentity) -> Result<Option<SavedRegistration>> {
    let path=registration_path(owner,identity)?;
    let meta=match fs::symlink_metadata(&path) {
        Err(error) if error.kind()==std::io::ErrorKind::NotFound => return Ok(None),
        value => value.map_err(|_|STALE)?,
    };
    if !meta.is_file() || meta.file_type().is_symlink() || meta.len()>40_960 { return Err(STALE); }
    let record:SavedRegistration=serde_json::from_slice(&fs::read(path).map_err(|_|STALE)?).map_err(|_|STALE)?;
    if record.version!=1 || record.owner!=*identity || record.source_workspace_id!=owner.scope.personal_workspace_id
        || record.actor.source_workspace_id!=record.source_workspace_id || record.actor.owner_member_id!=identity.member_id
        || record.actor.actor_id==identity.member_id || record.actor.validate().is_err() { return Err(STALE); }
    Ok(Some(record))
}

fn save_registration(owner: &Owner, identity: &OwnerIdentity, actor: &ServerConversationGuestAiActor,
    watermark:u64) -> Result<()> {
    let path=registration_path(owner,identity)?;
    let temporary=path.with_extension(format!("{}.tmp",random_hex::<16>()?));
    let record=SavedRegistration {version:1,owner:identity.clone(),source_workspace_id:owner.scope.personal_workspace_id.clone(),
        actor:actor.clone(),watermark};
    let bytes=serde_json::to_vec(&record).map_err(|_|STALE)?;
    if bytes.len()>40_960 { return Err(STALE); }
    fs::create_dir_all(&owner.scope.metadata_dir).map_err(|_|STALE)?;
    let result=(|| {
        let mut file=OpenOptions::new().write(true).create_new(true).open(&temporary).map_err(|_|STALE)?;
        file.write_all(&bytes).and_then(|_|file.sync_all()).map_err(|_|STALE)?;
        local_publish(owner,||fs::rename(&temporary,&path).map_err(|_|STALE))
    })();
    if result.is_err() { let _=fs::remove_file(&temporary); }
    result
}

#[derive(PartialEq, Eq)]
struct ProbeGrant {
    generation: u64,
    policy_generation: u64,
    capabilities: BTreeSet<String>,
}

impl ProbeGrant {
    fn capture(snapshot: &AuthSnapshot) -> Self {
        Self {generation:snapshot.generation,policy_generation:snapshot.session.policy_generation,
            capabilities:snapshot.session.granted_capabilities.iter().cloned().collect()}
    }
}

#[derive(Default)]
pub(super) struct Relay {
    owner: Option<OwnerIdentity>,
    probe_grant: Option<ProbeGrant>,
    actor: Option<ServerConversationGuestAiActor>,
    watermark: u64,
    deliveries: Vec<Delivery>,
    mutations: BTreeSet<String>,
    unknown_publications: BTreeMap<String, UnknownPublication>,
}

impl Relay {
    fn actor(&self, enabled: bool) -> Result<&ServerConversationGuestAiActor> {
        self.actor.as_ref().filter(|actor| !enabled || actor.enabled).ok_or(DENIED)
    }

    fn check_authentication(&self, owner: &OwnerIdentity, grant: &ProbeGrant, probing: bool) -> Result<()> {
        let Some(previous)=self.probe_grant.as_ref() else {return if probing {Ok(())} else {Err(DENIED)};};
        if self.owner.as_ref()!=Some(owner) || previous.policy_generation!=grant.policy_generation
            || previous.capabilities!=grant.capabilities || previous.generation>grant.generation {return Err(DENIED);}
        if previous.generation<grant.generation && !probing {return Err(RENEWED);}
        Ok(())
    }

    fn prepare(&self, call: &GuestCall, owner: &OwnerIdentity, grant: &ProbeGrant, local: &str) -> Result<Value> {
        checked_hex(local, 32)?;
        if local == owner.workspace_id { return Err(DENIED); }
        if let Some(id) = call.mutation_id() {
            checked_hex(id, 32)?;
            if self.mutations.contains(id) { return Err(UNKNOWN); }
            if self.mutations.len() >= 64 { return Err("server.client_pending_limit"); }
        }
        self.check_authentication(owner,grant,matches!(call,GuestCall::Probe(_)))?;
        let output = match call {
            GuestCall::Probe(_) => json!({}),
            GuestCall::Register(v) => {
                // Disable must not create a new guest or change any profile metadata.
                let prior = if v.enabled { None } else { Some(self.actor(false)?) };
                let typed = ServerConversationGuestAiRegisterRequest {
                    mutation_id:v.mutation_id.clone(),source_workspace_id:local.to_owned(),
                    display_name:prior.map_or_else(|| v.display_name.clone(), |actor| actor.display_name.clone()),
                    avatar_data_url:prior.map_or_else(|| v.avatar_data_url.clone(), |actor| actor.avatar_data_url.clone()),
                    enabled:v.enabled,
                };
                typed.validate().map_err(|_|INVALID)?;
                json!(typed)
            }
            GuestCall::Pull(_) => {
                self.actor(true)?;
                json!(ServerConversationGuestAiPullRequest {source_workspace_id:local.to_owned()})
            }
            GuestCall::Source(v) => {
                let actor=self.actor(true)?;
                let original=self.deliveries.iter().find(|row| row.incoming.message.message_id==v.message_id).ok_or(DENIED)?;
                if original.incoming.message.thread_id!=v.conversation_id
                    || original.incoming.message.workspace_event_sequence!=v.workspace_event_sequence { return Err(DENIED); }
                json!({"version":1,"source_workspace_id":local,"actor_id":actor.actor_id,"conversation_id":v.conversation_id,
                    "message_id":v.message_id,"workspace_event_sequence":v.workspace_event_sequence})
            }
            GuestCall::Ack(v) => {
                let actor=self.actor(true)?;
                let index=self.deliveries.iter().position(|row| row.incoming.message.workspace_event_sequence==v.sequence).ok_or(DENIED)?;
                if !self.deliveries[..=index].iter().all(Delivery::complete) { return Err(DENIED); }
                json!(ServerConversationGuestAiAckRequest {mutation_id:v.mutation_id.clone(),source_workspace_id:local.to_owned(),
                    actor_id:actor.actor_id.clone(),sequence:v.sequence})
            }
            GuestCall::Publish(v) => {
                // OFF stops admission; the server still requires the original accepted thread.
                let actor=self.actor(false)?;
                check_publication_id(&v.publication_id)?;
                if self.unknown_publications.contains_key(&v.publication_id) { return Err(UNKNOWN); }
                let legacy=ServerConversationGuestAiPublishRequest {mutation_id:v.mutation_id.clone(),
                    source_workspace_id:local.to_owned(),actor_id:actor.actor_id.clone(),conversation_id:v.conversation_id.clone(),
                    publication_id:v.publication_id.clone(),text:v.text.clone()};
                legacy.validate().map_err(|_|INVALID)?;
                v.content.validate_message().map_err(|_|INVALID)?;
                if v.text!=v.content.legacy_body() { return Err(INVALID); }
                let has_media=v.content.parts.iter().any(|part|matches!(part,ConversationContentPartV1::Attachment {..}));
                if has_media!=v.media_run.is_some() || v.content.parts.iter().any(|part| matches!(part,
                    ConversationContentPartV1::Attachment {attachment,..} if attachment.metadata.meme.is_some()
                        || attachment.metadata.sticker.is_some() || attachment.media_ref.mime_type!="image/png"
                        || attachment.media_ref.animated)) { return Err(INVALID); }
                let mut output=json!(legacy);
                output["version"]=json!(1);
                output["content"]=json!(v.content);
                output
            }
            GuestCall::Receipt(v) => {
                let actor=self.actor(false)?;
                checked_hex(&v.conversation_id,32)?;
                check_publication_id(&v.publication_id)?;
                checked_hex(&v.content_sha256,64)?;
                if self.unknown_publications.get(&v.publication_id).is_some_and(|pending|
                    pending.actor_id!=actor.actor_id || pending.conversation_id!=v.conversation_id
                        || pending.content_sha256!=v.content_sha256) { return Err(DENIED); }
                json!({"version":1,"source_workspace_id":local,"actor_id":actor.actor_id,"conversation_id":v.conversation_id,
                    "publication_id":v.publication_id,"content_sha256":v.content_sha256})
            }
        };
        Ok(output)
    }

    fn observe(&mut self, call: &GuestCall, args: &Value, owner: OwnerIdentity, grant: ProbeGrant, data: Value) -> Result<Value> {
        fn decode<T: serde::de::DeserializeOwned>(value: Value) -> Result<T> {
            serde_json::from_value(value).map_err(|_|RESPONSE)
        }
        fn exact_fields(value: &Value, fields: &[&str]) -> bool {
            value.as_object().is_some_and(|object|object.len()==fields.len() && fields.iter().all(|field|object.contains_key(*field)))
        }
        match call {
            GuestCall::Probe(_) => {
                if data != json!({"capabilities":{"version":1,"capability":CAPABILITY}}) { return Err(RESPONSE); }
                if self.owner.as_ref()!=Some(&owner) { *self=Self::default(); }
                if self.probe_grant.as_ref()!=Some(&grant) { self.deliveries.clear(); }
                self.owner=Some(owner);
                self.probe_grant=Some(grant);
            }
            GuestCall::Register(_) => {
                let result:ServerConversationGuestAiRegisterResult=decode(data.clone())?;
                result.validate().map_err(|_|RESPONSE)?;
                let actor=&result.actor;
                if actor.owner_member_id!=owner.member_id || actor.actor_id==owner.member_id
                    || args["source_workspace_id"].as_str()!=Some(&actor.source_workspace_id)
                    || args["display_name"].as_str()!=Some(&actor.display_name)
                    || args["avatar_data_url"]!=json!(actor.avatar_data_url)
                    || args["enabled"].as_bool()!=Some(actor.enabled)
                    || self.actor.as_ref().is_some_and(|old|old.actor_id!=actor.actor_id)
                    || result.watermark<self.watermark { return Err(RESPONSE); }
                self.watermark=result.watermark;
                self.actor=Some(result.actor);
                self.deliveries.clear();
            }
            GuestCall::Pull(_) => {
                let result:ServerConversationGuestAiPullResult=decode(data.clone())?;
                result.validate().map_err(|_|RESPONSE)?;
                let actor=self.actor(true)?;
                let mut ids=BTreeSet::new();
                if result.actor_id!=actor.actor_id || result.watermark<self.watermark
                    || result.deliveries.iter().any(|row| {
                        row.message.author_member_id==actor.actor_id
                        || row.local_owner!=(row.message.author_member_id==owner.member_id)
                        || !ids.insert(&row.message.message_id)
                    }) { return Err(RESPONSE); }
                self.watermark=result.watermark;
                self.deliveries=result.deliveries.into_iter()
                    .map(|incoming|Delivery {incoming,content:None,downloaded:BTreeSet::new()}).collect();
            }
            GuestCall::Source(v) => {
                if !exact_fields(&data,&["version","request","content"]) || data["version"].as_u64()!=Some(1)
                    || &data["request"]!=args { return Err(RESPONSE); }
                let value:ConversationContentV1=decode(data["content"].clone())?;
                value.validate_message().map_err(|_|RESPONSE)?;
                let row=self.deliveries.iter_mut().find(|row|row.incoming.message.message_id==v.message_id).ok_or(RESPONSE)?;
                if value.legacy_body()!=row.incoming.message.body_text
                    || row.content.as_ref().is_some_and(|old| old!=&value) { return Err(RESPONSE); }
                row.content=Some(value);
            }
            GuestCall::Ack(v) => {
                let result:ServerConversationGuestAiAckResult=decode(data.clone())?;
                result.validate().map_err(|_|RESPONSE)?;
                if result.actor_id!=self.actor(true)?.actor_id || result.watermark!=v.sequence { return Err(RESPONSE); }
                self.watermark=result.watermark;
                self.deliveries.retain(|row|row.incoming.message.workspace_event_sequence>result.watermark);
            }
            GuestCall::Publish(v) => {
                let result:ServerConversationGuestAiPublishResult=decode(data.clone())?;
                result.validate().map_err(|_|RESPONSE)?;
                self.unknown_publications.remove(&v.publication_id);
            }
            GuestCall::Receipt(v) => {
                if !exact_fields(&data,&["receipt"]) { return Err(RESPONSE); }
                if !data["receipt"].is_null() {
                    let result:ServerConversationGuestAiPublishResult=decode(data["receipt"].clone())?;
                    result.validate().map_err(|_|RESPONSE)?;
                    if let Some(pending)=self.unknown_publications.remove(&v.publication_id) {
                        self.mutations.remove(&pending.mutation_id);
                    }
                }
            }
        }
        if let Some(id)=call.mutation_id() { self.mutations.remove(id); }
        Ok(data)
    }
}

pub(super) fn invoke(owner: &Owner, call: &GuestCall, attempted: &AtomicBool) -> Result<Value> {
    let has_upload=matches!(call,GuestCall::Publish(v) if v.media_run.is_some());
    let deadline=Instant::now()+Duration::from_secs(if has_upload {60} else {15});
    let mut relay=owner.guest_relay.lock().map_err(|_|STALE)?;
    let snapshot=ensure_authentication(owner,deadline)?;
    let identity=OwnerIdentity::capture(&snapshot.session)?;
    let grant=ProbeGrant::capture(&snapshot);
    let local=&owner.scope.personal_workspace_id;
    let arguments=match relay.prepare(call,&identity,&grant,local) {
        Err(UNKNOWN) => { attempted.store(true,Ordering::Release); return Err(UNKNOWN); }
        result => result?,
    };
    let (effect,required)=if call.mutation_id().is_some() {
        (RemoteRequestEffect::Mutation,"conversation.write")
    } else {
        (RemoteRequestEffect::ReadOnly,"conversation.read")
    };
    let invocation=WorkspaceRemoteCapabilityInvokeRequest {workspace_id:identity.workspace_id.clone(),
        content_id:CONTENT_ID.to_owned(),action:call.action().to_owned(),effect,arguments,
        idempotency_key:call.mutation_id().map(str::to_owned)};
    if let GuestCall::Publish(v)=call {
        if let Some(run)=&v.media_run {
            let scope=run.scope(&identity,local,&v.conversation_id)?;
            let actor=relay.actor(false)?;
            for part in &v.content.parts {
                let ConversationContentPartV1::Attachment {attachment,..}=part else {continue;};
                let binding=v.media_binding(&identity,actor,&attachment.media_ref);
                // A failed staging transfer cannot have created a chat message.
                media::upload_guest(owner,binding,&run.run_id,&scope,snapshot.clone(),deadline)?;
            }
            require_snapshot(owner,&snapshot)?;
        }
    }
    let request=capability_request(&invocation,&snapshot.session,required,unix_time_ms()?)?;
    // The app already stopped its pump; a failed remote disable must not resume native reads.
    if matches!(call,GuestCall::Register(v) if !v.enabled) {
        let watermark=relay.watermark;
        if let Some(actor)=relay.actor.as_mut() {
            actor.enabled=false;
            save_registration(owner,&identity,actor,watermark)?;
        }
        relay.deliveries.clear();
    }
    let mut connection=control_lease(owner,&snapshot,ControlLane::Control,deadline).map_err(|error|remote_code(&error))?;
    require_snapshot(owner,&snapshot)?;
    if let Some(id)=call.mutation_id() {
        if let GuestCall::Publish(v)=call {
            let pending=UnknownPublication {actor_id:relay.actor(false)?.actor_id.clone(),conversation_id:v.conversation_id.clone(),
                mutation_id:id.to_owned(),content_sha256:v.content.fingerprint().map_err(|_|INVALID)?};
            relay.unknown_publications.insert(v.publication_id.clone(),pending);
        }
        relay.mutations.insert(id.to_owned());
        attempted.store(true,Ordering::Release);
    }
    let result=(|| {
        let wire=exchange(&mut connection,RemoteWireRequest::Session {request:Box::new(request.clone())})?;
        require_snapshot(owner,&snapshot)?;
        let response=capability_result(&request,&invocation,wire)?;
        Ok(response.data)
    })().map_err(|error| match error {
        ClientError::Remote(ref remote) if matches!(call,GuestCall::Probe(_))
            && matches!(remote.code.as_str(),"remote.unsupported_operation"|"remote.capability_operation_unsupported") => "remote.unsupported_operation",
        _ => remote_code(&error),
    })?;
    let cold_registration=if matches!(call,GuestCall::Probe(_)) && relay.owner.as_ref()!=Some(&identity) {
        load_registration(owner,&identity)?
    } else { None };
    let data=relay.observe(call,&invocation.arguments,identity.clone(),grant,result)?;
    if let Some(saved)=cold_registration {
        relay.watermark=saved.watermark;
        relay.actor=Some(saved.actor);
    }
    if matches!(call,GuestCall::Register(_)) {
        if let Err(error)=save_registration(owner,&identity,relay.actor(false)?,relay.watermark) {
            // An unrecorded enabled actor must not admit local work after a storage failure.
            if let Some(actor)=relay.actor.as_mut() { actor.enabled=false; }
            return Err(error);
        }
    }
    require_snapshot(owner,&snapshot)?;
    connection.finish_success();
    Ok(json!({"owner_handle":owner.handle,"native_generation":owner.scope.current.generation,"epoch":owner.epoch,
        "verified_authentication":verified_authentication(snapshot.generation,&snapshot.session)?,"source_workspace_id":local,
        "result":{"content_id":invocation.content_id,"action":invocation.action,"data":data}}))
}

pub(super) fn download(owner: &Owner, message_id: &str, part_id: &str) -> Result<Value> {
    checked_hex(message_id,32)?;
    let deadline=Instant::now()+Duration::from_secs(60);
    let mut relay=owner.guest_relay.lock().map_err(|_|STALE)?;
    let snapshot=ensure_authentication(owner,deadline)?;
    let identity=OwnerIdentity::capture(&snapshot.session)?;
    relay.check_authentication(&identity,&ProbeGrant::capture(&snapshot),false)?;
    relay.actor(true)?;
    let row=relay.deliveries.iter_mut().find(|row|row.incoming.message.message_id==message_id).ok_or(DENIED)?;
    let media_ref=row.content.as_ref().ok_or(DENIED)?.parts.iter().find_map(|part| match part {
        ConversationContentPartV1::Attachment {part_id:id,attachment} if id==part_id => Some(attachment.media_ref.clone()),
        _=>None,
    }).ok_or(DENIED)?;
    let lease=format!("server-inbound:{}:{}:{message_id}",identity.scope_key(&owner.scope.personal_workspace_id)?,
        row.incoming.message.thread_id);
    let binding=ConversationMediaDownloadBindingV1 {version:1,
        scope:PdiRelayScopeV1::Server {server_id:identity.server_id,workspace_id:identity.workspace_id},
        conversation_id:row.incoming.message.thread_id.clone(),message_id:message_id.to_owned(),media_ref};
    let mut result=media::download_guest(owner,binding,snapshot.clone(),deadline,&lease)?;
    require_snapshot(owner,&snapshot)?;
    row.downloaded.insert(part_id.to_owned());
    result["verified_authentication"]=verified_authentication(snapshot.generation,&snapshot.session)?;
    result["source_workspace_id"]=json!(owner.scope.personal_workspace_id);
    Ok(result)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn grant(generation: u64, policy_generation: u64, capabilities: &[&str]) -> ProbeGrant {
        ProbeGrant {generation,policy_generation,capabilities:capabilities.iter().map(|name|(*name).to_owned()).collect()}
    }

    #[test]
    fn only_same_owner_policy_and_capabilities_can_renew_a_guest_probe() {
        let owner=OwnerIdentity {server_id:"1".repeat(32),workspace_id:"2".repeat(32),member_id:"c".repeat(32),
            person_id:"3".repeat(64),device_id:"4".repeat(32)};
        let local="b".repeat(32);
        let caps=["conversation.read","conversation.write"];
        let probe=GuestCall::Probe(Empty {});
        let pull=GuestCall::Pull(Empty {});
        let mut relay=Relay::default();
        assert_eq!(relay.prepare(&pull,&owner,&grant(5,2,&caps),&local).unwrap_err(),DENIED);
        let args=relay.prepare(&probe,&owner,&grant(5,2,&caps),&local).unwrap();
        let proof=json!({"capabilities":{"version":1,"capability":CAPABILITY}});
        relay.observe(&probe,&args,owner.clone(),grant(5,2,&caps),proof.clone()).unwrap();
        assert_eq!(relay.prepare(&pull,&owner,&grant(6,2,&caps),&local).unwrap_err(),RENEWED);
        let args=relay.prepare(&probe,&owner,&grant(6,2,&caps),&local).unwrap();
        relay.observe(&probe,&args,owner.clone(),grant(6,2,&caps),proof).unwrap();
        assert!(relay.check_authentication(&owner,&grant(6,2,&caps),false).is_ok());
        for bad in [grant(5,2,&caps),grant(7,3,&caps),grant(7,2,&caps[..1])] {
            assert_eq!(relay.prepare(&probe,&owner,&bad,&local).unwrap_err(),DENIED);
        }
        let mut other=owner.clone();other.member_id="e".repeat(32);
        assert_eq!(relay.prepare(&probe,&other,&grant(7,2,&caps),&local).unwrap_err(),DENIED);
    }

    #[test]
    fn guest_media_keeps_local_run_proof_out_of_wire_and_binds_original_receipt() {
        let owner=OwnerIdentity {server_id:"1".repeat(32),workspace_id:"2".repeat(32),member_id:"c".repeat(32),
            person_id:"3".repeat(64),device_id:"4".repeat(32)};
        let local="b".repeat(32);
        let actor=ServerConversationGuestAiActor {actor_id:"d".repeat(32),owner_member_id:owner.member_id.clone(),
            source_workspace_id:local.clone(),display_name:"Test Guest".into(),avatar_data_url:None,enabled:false};
        let caps=["conversation.read","conversation.write"];
        let observed=grant(6,2,&caps);
        let mut relay=Relay {owner:Some(owner.clone()),actor:Some(actor.clone()),probe_grant:Some(grant(6,2,&caps)),..Relay::default()};
        let content=json!({"version":1,"parts":[
            {"kind":"text","part_id":"lead","text":"Before "},
            {"kind":"attachment","part_id":"image","attachment":{"media_ref":{"version":1,"media_id":"f".repeat(32),
                "sha256":"3c4e6cf66fba57972cf3b66cdb8e950a79adbb51679daeac47f97be9bf72d199","byte_length":79,
                "mime_type":"image/png","width":2,"height":2,"animated":false},"display_name":"fixture.png","metadata":{}}},
            {"kind":"text","part_id":"tail","text":" after"}]});
        let projected=serde_json::from_value::<ConversationContentV1>(content.clone()).unwrap();
        let publication="ycp1:0123456789abcdef0123456789abcdef:2:1";
        let arguments=json!({"mutation_id":"a".repeat(32),"conversation_id":"e".repeat(32),"publication_id":publication,
            "text":projected.legacy_body(),"content":content,"media_run":{"run_id":format!("run_{}","5".repeat(32)),"kind":"direct"}});
        let decode=|args:Value| serde_json::from_value::<GuestCall>(json!({"action":PUBLISH,"arguments":args}));
        let mut without_proof=arguments.clone();without_proof.as_object_mut().unwrap().remove("media_run");
        assert!(relay.prepare(&decode(without_proof).unwrap(),&owner,&observed,&local).is_err());
        let mut injected=arguments.clone();injected["media_run"]["local_path"]=json!("arbitrary.png");
        assert!(decode(injected).is_err());
        let call=decode(arguments.clone()).unwrap();
        let wire=relay.prepare(&call,&owner,&observed,&local).unwrap();
        let GuestCall::Publish(value)=call else { panic!("wrong action"); };
        assert_eq!(wire,json!({"version":1,"mutation_id":arguments["mutation_id"],"conversation_id":arguments["conversation_id"],
            "publication_id":publication,"source_workspace_id":local,"actor_id":actor.actor_id,
            "content":arguments["content"],"text":arguments["text"]}));
        let ConversationContentPartV1::Attachment {attachment,..}=&value.content.parts[1] else {panic!("no image");};
        let binding=value.media_binding(&owner,&actor,&attachment.media_ref);
        assert_eq!(serde_json::to_value(&binding.publication).unwrap(),json!({"kind":"guest_reply","publication_id":publication,
            "source_workspace_id":local,"actor_id":actor.actor_id}));
        binding.validate().unwrap();
        let mut wrong_scope=binding.clone();
        wrong_scope.scope=PdiRelayScopeV1::Personal {workspace_id:owner.workspace_id.clone()};
        assert!(wrong_scope.validate().is_err());
        assert!(value.media_run.as_ref().unwrap().scope(&owner,&local,&value.conversation_id).unwrap().ends_with(&format!(":direct:{}","e".repeat(32))));

        let fingerprint=value.content.fingerprint().unwrap();
        relay.unknown_publications.insert(publication.into(),UnknownPublication {actor_id:actor.actor_id.clone(),
            conversation_id:value.conversation_id.clone(),mutation_id:value.mutation_id.clone(),content_sha256:fingerprint.clone()});
        let duplicate=decode(arguments).unwrap();
        assert_eq!(relay.prepare(&duplicate,&owner,&observed,&local).unwrap_err(),UNKNOWN);
        let receipt=|content_sha256|GuestCall::Receipt(Receipt {conversation_id:value.conversation_id.clone(),
            publication_id:publication.into(),content_sha256});
        assert!(relay.prepare(&receipt("9".repeat(64)),&owner,&observed,&local).is_err());
        let lookup=relay.prepare(&receipt(fingerprint.clone()),&owner,&observed,&local).unwrap();
        assert_eq!(lookup,json!({"version":1,"source_workspace_id":local,"actor_id":actor.actor_id,
            "conversation_id":value.conversation_id,"publication_id":publication,"content_sha256":fingerprint}));
    }
}
