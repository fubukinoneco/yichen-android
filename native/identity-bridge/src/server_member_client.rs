//! Fixed Human conversation projection. No caller session or raw invoke.
use serde::Deserialize;
use serde_json::{Value, json};
use sha2::{Digest, Sha256};
use yichen_contracts::*;
use yichen_interconnect::client::{capability_request, capability_result, unix_time_ms, ClientError};
const INVALID: &str = "server.client_request_invalid";
const RESPONSE: &str = "server.client_response_invalid";
const RESPONSE_PART_FIELDS: [&str; 5] = [
    "response_id", "response_ordinal", "response_segment_count",
    "response_delivery_status", "response_error_code",
];

fn framework_response_part(value: &Value) -> Option<Value> {
    let part = value.as_object()?;
    let ordinal = part.get("response_ordinal")?.as_u64()?;
    let count = part.get("response_segment_count")?.as_u64()?;
    if part.get("response_id")?.as_str()?.is_empty() || ordinal >= count
        || count > 9_007_199_254_740_991 // The Desktop receiver uses safe JSON integers.
        || part.get("response_delivery_status").is_some_and(|status| {
            !matches!(status.as_str(), Some("delivered" | "failed" | "publication_uncertain"))
        })
        || part.get("response_error_code").is_some_and(|code| !code.is_null() && !code.is_string())
    {
        return None;
    }
    Some(Value::Object(RESPONSE_PART_FIELDS.into_iter()
        .filter_map(|key| part.get(key).map(|value| (key.to_owned(), value.clone())))
        .collect()))
}

fn guest_framework_response_part(value: &Value) -> Option<Value> {
    let part = value.as_object()?;
    let id = part.get("response_id")?.as_str()?;
    let ordinal = part.get("response_ordinal")?.as_u64()?;
    let count = part.get("response_segment_count")?.as_u64()?;
    if hex_id(id, 32).is_err() || !(2..=40).contains(&count) || ordinal >= count
        || part.get("response_delivery_status")?.as_str()? != "delivered"
    {
        return None;
    }
    Some(json!({
        "response_id": id,
        "response_ordinal": ordinal,
        "response_segment_count": count,
        "response_delivery_status": "delivered"
    }))
}

fn history_with_response_parts(
    page: impl serde::Serialize,
    messages: impl IntoIterator<Item = (String, Value)>,
) -> Value {
    let mut data = json!({"message_page":page});
    let parts: serde_json::Map<String, Value> = messages.into_iter().collect();
    if !parts.is_empty() {
        data["message_parts"] = Value::Object(parts);
    }
    data
}

fn visible_business_account_id(value: &Value) -> Option<&str> {
    let raw = value.as_str()?;
    // Field-specific parity with Desktop/Kotlin: ECMAScript whitespace, not Rust trim.
    let blank = raw.chars().all(|ch| matches!(ch as u32,
        0x0009..=0x000d | 0x0020 | 0x00a0 | 0x1680 | 0x2000..=0x200a |
        0x2028 | 0x2029 | 0x202f | 0x205f | 0x3000 | 0xfeff));
    if raw.chars().count() > 128 || blank || raw.chars().any(|ch| (ch as u32) < 32 || ch == '\u{007f}') {
        return None;
    }
    Some(raw)
}

#[derive(Clone, Deserialize)]
#[serde(tag = "action", content = "arguments", deny_unknown_fields)]
pub(crate) enum ConversationCall {
    #[serde(rename = "conversation.session_list")]
    SessionList(ConversationSessionListRequestV1),
    #[serde(rename = "conversation.session_create")]
    SessionCreate(ConversationSessionCreateRequestV1),
    #[serde(rename = "conversation.session_rename")]
    SessionRename(ConversationSessionRenameRequestV1),
    #[serde(rename = "conversation.session_close")]
    SessionClose(ConversationSessionCloseRequestV1),
    #[serde(rename = "conversation.file_capabilities_v1")]
    FileCapabilities(Empty),
    #[serde(rename = "conversation.file_prepare_v1")]
    FilePrepare(ServerConversationFilePrepareArgumentsV1),
    #[serde(rename = "conversation.file_message_send_v1")]
    FileSend(ServerConversationFileSendArgumentsV1),
    #[serde(rename = "conversation.file_message_receipt_v1")]
    FileReceipt(ConversationFileReceiptArgumentsV1),
    #[serde(rename = "conversation.file_metadata_v1")]
    FileMetadata(ConversationFileMetadataArgumentsV1),
    #[serde(rename = "conversation.content_capabilities")]
    ContentCapabilities(Empty),
    #[serde(rename = "conversation.content_messages_list_v1")]
    ContentMessages(Messages),
    #[serde(rename = "conversation.content_prepare_v1")]
    ContentPrepare(ContentPrepare),
    #[serde(rename = "conversation.content_message_send_v1")]
    ContentSend(ContentSend),
    #[serde(rename = "conversation.content_message_receipt_v1")]
    ContentReceipt(ContentSend),
    #[serde(rename = "conversation.directory")]
    Directory(Directory),
    #[serde(rename = "conversation.roster")]
    Roster(Roster),
    #[serde(rename = "conversation.guest_ai_directory")]
    GuestAiDirectory(ServerConversationGuestAiDirectoryRequest),
    #[serde(rename = "conversation.threads_list")]
    Threads(Threads),
    #[serde(rename = "conversation.messages_list")]
    Messages(Messages),
    #[serde(rename = "conversation.thread_members")]
    Members(Members),
    #[serde(rename = "conversation.message_send")]
    Send(Send),
    #[serde(rename = "conversation.message_receipt")]
    Receipt(Send),
    #[serde(rename = "conversation.live_poll")]
    Live(Live),
    #[serde(rename = "conversation.read_update")]
    Read(Read),
    #[serde(rename = "conversation.presence_update")]
    Presence(Presence),
}
#[derive(Clone, Deserialize)]
#[serde(deny_unknown_fields)]
pub(crate) struct Empty {}
#[derive(Clone, Deserialize)]
#[serde(deny_unknown_fields)]
pub(crate) struct Roster { pub after_actor_id: Option<String>, pub limit: u32 }
#[derive(Clone, Deserialize)]
#[serde(deny_unknown_fields)]
pub(crate) struct Live { pub thread_id: String, pub epoch: String }
#[derive(Clone, Deserialize)]
#[serde(deny_unknown_fields)]
pub(crate) struct Read { pub mutation_id: String, pub thread_id: String, pub last_read_thread_sequence: u64 }
#[derive(Clone, Deserialize)]
#[serde(deny_unknown_fields)]
pub(crate) struct Presence { pub mutation_id: String, pub presence: Option<ServerConversationPresenceDraft> }
#[derive(Clone, Deserialize)]
#[serde(deny_unknown_fields)]
pub(crate) struct Directory { pub after_member_id: Option<String>, pub limit: u32 }
#[derive(Clone, Deserialize)]
#[serde(deny_unknown_fields)]
pub(crate) struct Threads {
    pub snapshot_workspace_event_sequence: Option<u64>,
    pub before_workspace_event_sequence: Option<u64>,
    pub before_thread_id: Option<String>, pub limit: u32,
}
#[derive(Clone, Deserialize)]
#[serde(deny_unknown_fields)]
pub(crate) struct Messages { pub thread_id: String, pub before_thread_sequence: Option<u64>, pub limit: u32 }
#[derive(Clone, Deserialize)]
#[serde(deny_unknown_fields)]
pub(crate) struct Members { pub thread_id: String, pub after_member_id: Option<String>, pub limit: u32 }
#[derive(Clone, Deserialize)]
#[serde(deny_unknown_fields)]
pub(crate) struct Send {
    pub mutation_id: String, pub target: ServerConversationMessageTarget,
    pub reply_to_message_id: Option<String>, pub body_text: String,
}
#[derive(Clone, Deserialize)]
#[serde(deny_unknown_fields)]
pub(crate) struct ContentPrepare {pub mutation_id:String,pub target:ServerConversationMessageTarget}
#[derive(Clone, Deserialize)]
#[serde(deny_unknown_fields)]
pub(crate) struct ContentSend {
    pub mutation_id:String,pub target:ServerConversationMessageTarget,pub reply_to_message_id:Option<String>,
    pub body_text:String,pub content:ConversationContentV1,
}
impl ContentSend {
    fn legacy(&self)->Send {Send {mutation_id:self.mutation_id.clone(),target:self.target.clone(),
        reply_to_message_id:self.reply_to_message_id.clone(),body_text:self.body_text.clone()}}
}
pub(crate) struct PreparedCall {
    pub invocation: WorkspaceRemoteCapabilityInvokeRequest,
    pub request: RemoteRequestEnvelope<Value>,
    call: ConversationCall,
    member_id: String,
    server_id: String,
    prepared_at: u64,
}
impl ConversationCall {
    pub(crate) fn action(&self) -> &'static str {
        match self {
            Self::SessionList(_) => "conversation.session_list",
            Self::SessionCreate(_) => "conversation.session_create",
            Self::SessionRename(_) => "conversation.session_rename",
            Self::SessionClose(_) => "conversation.session_close",
            Self::FileCapabilities(_)=>CONVERSATION_FILE_CAPABILITIES_ACTION,
            Self::FilePrepare(_)=>CONVERSATION_FILE_PREPARE_ACTION,
            Self::FileSend(_)=>CONVERSATION_FILE_SEND_ACTION,
            Self::FileReceipt(_)=>CONVERSATION_FILE_RECEIPT_ACTION,
            Self::FileMetadata(_)=>CONVERSATION_FILE_METADATA_ACTION,
            Self::ContentCapabilities(_) => "conversation.content_capabilities",
            Self::ContentMessages(_) => "conversation.content_messages_list_v1",
            Self::ContentPrepare(_) => CONVERSATION_CONTENT_PREPARE_ACTION,
            Self::ContentSend(_) => CONVERSATION_CONTENT_SEND_ACTION,
            Self::ContentReceipt(_) => CONVERSATION_CONTENT_RECEIPT_ACTION,
            Self::Directory(_) => "conversation.directory", Self::Roster(_) => "conversation.roster",
            Self::GuestAiDirectory(_) => "conversation.guest_ai_directory", Self::Threads(_) => "conversation.threads_list",
            Self::Messages(_) => "conversation.messages_list", Self::Members(_) => "conversation.thread_members",
            Self::Send(_) => "conversation.message_send", Self::Receipt(_) => "conversation.message_receipt",
            Self::Live(_) => "conversation.live_poll", Self::Read(_) => "conversation.read_update",
            Self::Presence(_) => "conversation.presence_update",
        }
    }
    pub(crate) fn mutation_id(&self) -> Option<&str> {
        match self { Self::Send(value) => Some(&value.mutation_id), Self::Read(value) => Some(&value.mutation_id),
            Self::Presence(value) => Some(&value.mutation_id), Self::ContentSend(value)=>Some(&value.mutation_id),
            Self::ContentPrepare(value)=>Some(&value.mutation_id), Self::FilePrepare(value)=>Some(&value.mutation_id),
            Self::FileSend(value)=>Some(&value.mutation_id),
            Self::SessionCreate(value) => Some(&value.mutation_id),
            Self::SessionRename(value) => Some(&value.mutation_id),
            Self::SessionClose(value) => Some(&value.mutation_id), _ => None }
    }
    pub(crate) fn pending_message_id(&self) -> Option<&str> {
        match self {Self::Send(value)=>Some(&value.mutation_id),Self::ContentSend(value)=>Some(&value.mutation_id),Self::FileSend(value)=>Some(&value.mutation_id),_=>None}
    }
    pub(crate) fn resolved_mutation<'a>(&'a self, result: &Value) -> Option<&'a str> {
        match self { Self::Receipt(value) if result["data"]["receipt"]["result"].is_object() => Some(&value.mutation_id),
            Self::ContentReceipt(value) if result["data"]["receipt"]["result"].is_object()=>Some(&value.mutation_id),
            Self::FileReceipt(value) if result["data"]["receipt"]["result"].is_object()=>Some(&value.mutation_id),_ => None }
    }
    pub(crate) fn prepare(&self, session: &RemoteAuthenticatedSession, now: u64)
        -> Result<PreparedCall, &'static str> {
        let native_session = ServerConversationSessionRequest {
            workspace_id: session.workspace_id.clone(), session_id: session.session_id.clone(),
            member_id: session.member_id.clone().ok_or(INVALID)?, session_policy_generation: session.policy_generation,
        };
        let session_value = serde_json::to_value(&native_session).map_err(|_| INVALID)?;
        // Validate original complete requests after injecting native authority.
        macro_rules! checked {
            ($ty:ty, $value:expr) => {{
                let mut value = $value;
                value["session"] = session_value.clone(); value["now_unix_ms"] = json!(now);
                let typed: $ty = serde_json::from_value(value).map_err(|_| INVALID)?;
                typed.validate().map_err(|_| INVALID)?;
            }};
        }
        let (action, arguments) = match self {
            Self::SessionList(v) => {
                if let Some(cursor) = &v.cursor { hex_id(cursor, 32)?; }
                (self.action(), serde_json::to_value(v).map_err(|_| INVALID)?)
            }
            Self::SessionCreate(v) => {
                v.validate().map_err(|_| INVALID)?;
                if !matches!(&v.target, ConversationSessionTargetV1::Member { .. }) { return Err(INVALID); }
                (self.action(), serde_json::to_value(v).map_err(|_| INVALID)?)
            }
            Self::SessionRename(v) => {
                v.validate().map_err(|_| INVALID)?;
                validate_session_ref(&v.session, &session.workspace_id)?;
                (self.action(), serde_json::to_value(v).map_err(|_| INVALID)?)
            }
            Self::SessionClose(v) => {
                v.validate().map_err(|_| INVALID)?;
                validate_session_ref(&v.session, &session.workspace_id)?;
                (self.action(), serde_json::to_value(v).map_err(|_| INVALID)?)
            }
            Self::FileCapabilities(_)=>(CONVERSATION_FILE_CAPABILITIES_ACTION,json!({})),
            Self::FilePrepare(v)=>{
                native_session.validate().map_err(|_|INVALID)?;v.target.validate().map_err(|_|INVALID)?;
                hex_id(&v.mutation_id,32)?;
                (CONVERSATION_FILE_PREPARE_ACTION,serde_json::to_value(v).map_err(|_|INVALID)?)
            }
            Self::FileSend(v)=>{
                let original=file_send_invocation(v,session,now)?;
                (CONVERSATION_FILE_SEND_ACTION,original.arguments)
            }
            Self::FileReceipt(v)=>{
                hex_id(&v.mutation_id,32)?;hex_id(&v.request_fingerprint,64)?;
                (CONVERSATION_FILE_RECEIPT_ACTION,serde_json::to_value(v).map_err(|_|INVALID)?)
            }
            Self::FileMetadata(v)=>{
                hex_id(&v.conversation_id,32)?;
                if v.message_ids.len()>100 {return Err(INVALID);}
                let mut ids=std::collections::BTreeSet::new();
                for id in &v.message_ids {hex_id(id,32)?;if !ids.insert(id) {return Err(INVALID);}}
                (CONVERSATION_FILE_METADATA_ACTION,serde_json::to_value(v).map_err(|_|INVALID)?)
            }
            Self::ContentCapabilities(_) => ("conversation.content_capabilities", json!({})),
            Self::ContentMessages(v) => {
                let args=json!({"thread_id":v.thread_id,"before_thread_sequence":v.before_thread_sequence,"limit":v.limit});
                checked!(ServerConversationMessagesRequest,args.clone());
                ("conversation.content_messages_list_v1",args)
            }
            Self::ContentPrepare(v)=>{
                native_session.validate().map_err(|_|INVALID)?;v.target.validate().map_err(|_|INVALID)?;
                if v.mutation_id.len()!=32 || !v.mutation_id.bytes().all(|b|b.is_ascii_digit()||(b'a'..=b'f').contains(&b)) || now==0 {return Err(INVALID);}
                (CONVERSATION_CONTENT_PREPARE_ACTION,json!({"mutation_id":v.mutation_id,"target":v.target}))
            }
            Self::ContentSend(v)=>{
                let invocation=content_send_invocation(v,session,now)?;
                (CONVERSATION_CONTENT_SEND_ACTION,invocation.arguments)
            }
            Self::ContentReceipt(v)=>{
                let original=content_send_invocation(v,session,now)?;
                let fingerprint=pdi_relay_canonical_sha256(&original).map_err(|_|INVALID)?;
                (CONVERSATION_CONTENT_RECEIPT_ACTION,json!({"mutation_id":v.mutation_id,"request_fingerprint":fingerprint}))
            }
            Self::Directory(v) => {
                let args = json!({"after_member_id":v.after_member_id,"limit":v.limit});
                checked!(ServerConversationDirectoryRequest, args.clone());
                ("conversation.directory", args)
            }
            Self::Roster(v) => {
                let args = json!({"after_actor_id":v.after_actor_id,"limit":v.limit});
                checked!(ServerConversationRosterRequest, args.clone());
                ("conversation.roster", args)
            }
            Self::Live(v) => {
                let check = ServerConversationMessagesRequest {session:native_session.clone(),thread_id:v.thread_id.clone(),
                    before_thread_sequence:None,limit:1,now_unix_ms:now};
                check.validate().map_err(|_| INVALID)?;
                if v.epoch.is_empty() || v.epoch.len() > 128 || !v.epoch.is_ascii()
                    || v.epoch.chars().any(|ch| ch.is_control() || ch.is_whitespace()) {return Err(INVALID);}
                ("conversation.live_poll", json!({"thread_id":v.thread_id,"epoch":v.epoch}))
            }
            Self::Read(v) => {
                let args=json!({"mutation_id":v.mutation_id,"thread_id":v.thread_id,"last_read_thread_sequence":v.last_read_thread_sequence});
                let mut full=args.clone();full["session"]=session_value.clone();full["updated_at_unix_ms"]=json!(now);
                let typed:ServerConversationReadRequest=serde_json::from_value(full).map_err(|_| INVALID)?;
                typed.validate().map_err(|_| INVALID)?;
                ("conversation.read_update",args)
            }
            Self::Presence(v) => {
                let args=json!({"mutation_id":v.mutation_id,"presence":v.presence});
                let mut full=args.clone();full["session"]=session_value.clone();full["updated_at_unix_ms"]=json!(now);
                let typed:ServerConversationPresenceUpdateRequest=serde_json::from_value(full).map_err(|_| INVALID)?;
                typed.validate().map_err(|_| INVALID)?;
                ("conversation.presence_update",args)
            }
            Self::Receipt(v) => {
                // Fingerprinting is not authorization to send. A read-only grant may
                // observe the exact original intent after write permission is revoked.
                let original=send_invocation(v,session,now)?;
                let fingerprint=format!("{:x}",Sha256::digest(serde_json::to_vec(
                    &serde_json::to_value(original).map_err(|_|INVALID)?).map_err(|_|INVALID)?));
                ("conversation.message_receipt",json!({"mutation_id":v.mutation_id,"request_fingerprint":fingerprint}))
            }
            Self::GuestAiDirectory(v) => {
                v.validate().map_err(|_| INVALID)?;
                ("conversation.guest_ai_directory", serde_json::to_value(v).map_err(|_| INVALID)?)
            }
            Self::Threads(v) => {
                let args = json!({"snapshot_workspace_event_sequence":v.snapshot_workspace_event_sequence,
                    "before_workspace_event_sequence":v.before_workspace_event_sequence,"before_thread_id":v.before_thread_id,"limit":v.limit});
                checked!(ServerConversationThreadListRequest, args.clone());
                ("conversation.threads_list", args)
            }
            Self::Messages(v) => {
                let args = json!({"thread_id":v.thread_id,"before_thread_sequence":v.before_thread_sequence,"limit":v.limit});
                checked!(ServerConversationMessagesRequest, args.clone());
                ("conversation.messages_list", args)
            }
            Self::Members(v) => {
                let args = json!({"thread_id":v.thread_id,"after_member_id":v.after_member_id,"limit":v.limit});
                checked!(ServerConversationThreadMembersRequest, args.clone());
                ("conversation.thread_members", args)
            }
            Self::Send(v) => {
                let args = json!({"mutation_id":v.mutation_id,"target":v.target,"reply_to_message_id":v.reply_to_message_id,"body_text":v.body_text});
                let mut full = args.clone(); full["session"] = session_value; full["created_at_unix_ms"] = json!(now);
                let typed: ServerConversationMessageSendRequest = serde_json::from_value(full).map_err(|_| INVALID)?;
                typed.validate().map_err(|_| INVALID)?;
                ("conversation.message_send", args)
            }
        };
        let mutation = self.mutation_id();
        let operation=mobile_server_member_operation(action).or_else(||mobile_conversation_content_operation(action))
            .or_else(||mobile_conversation_file_operation(action)).ok_or(INVALID)?;
        let (content_id,effect,required)=(operation.content_id,operation.effect,operation.required_capability);
        let invocation = WorkspaceRemoteCapabilityInvokeRequest {
            workspace_id: session.workspace_id.clone(), content_id: content_id.to_owned(),
            action: action.to_owned(), effect,
            idempotency_key: mutation.map(str::to_owned), arguments,
        };
        let request = capability_request(&invocation, session,required, now)?;
        Ok(PreparedCall { invocation, request, call: self.clone(), member_id: native_session.member_id,
            server_id: session.server_id.clone().ok_or(INVALID)?, prepared_at:now })
    }
}

impl PreparedCall {
    pub(crate) fn decode(&self, response: RemoteWireResponse) -> Result<Value, ClientError> {
        self.decode_at(response,unix_time_ms()?)
    }
    fn decode_at(&self,response:RemoteWireResponse,observed_at:u64)->Result<Value,ClientError> {
        let result = capability_result(&self.request, &self.invocation, response)?;
        let data = &result.data;
        macro_rules! page {
            ($ty:ty, $field:literal) => {{
                let typed: $ty = serde_json::from_value(data.get($field).cloned().ok_or(RESPONSE)?).map_err(|_| RESPONSE)?;
                typed.validate().map_err(|_| RESPONSE)?; typed
            }};
        }
        let clean = match &self.call {
            ConversationCall::SessionList(_) | ConversationCall::SessionCreate(_) |
            ConversationCall::SessionRename(_) | ConversationCall::SessionClose(_) => {
                if data.as_object().is_none_or(|map| map.len() != 1) { return Err(RESPONSE.into()); }
                let result = data.get("result").ok_or(RESPONSE)?;
                self.validate_session_result(result)?;
                json!({"result": result})
            }
            ConversationCall::FileCapabilities(_)=>{
                let value:ConversationFilesCapabilitiesV1=serde_json::from_value(data.get("capabilities").cloned().ok_or(RESPONSE)?).map_err(|_|RESPONSE)?;
                if value!=ConversationFilesCapabilitiesV1::default() {return Err(RESPONSE.into());}
                json!({"capabilities":value})
            }
            ConversationCall::FilePrepare(v)=>{
                let value:ConversationFilePrepareResultV1=serde_json::from_value(data.get("result").cloned().ok_or(RESPONSE)?).map_err(|_|RESPONSE)?;
                if value.version!=1 || hex_id(&value.conversation_id,32).is_err() ||
                    matches!(&v.target,ServerConversationMessageTarget::Group {thread_id} | ServerConversationMessageTarget::DirectThread {thread_id}
                        if thread_id!=&value.conversation_id) {return Err(RESPONSE.into());}
                json!({"result":value})
            }
            ConversationCall::FileSend(v)=>{
                let sent:ServerConversationFileMessageSendResultV1=serde_json::from_value(data.get("result").cloned().ok_or(RESPONSE)?).map_err(|_|RESPONSE)?;
                validate_file_sent(&sent,Some(v),&self.member_id)?;json!({"result":sent})
            }
            ConversationCall::FileReceipt(v)=>{
                let receipt:ServerConversationFileMessageReceiptV1=serde_json::from_value(data.get("receipt").cloned().ok_or(RESPONSE)?).map_err(|_|RESPONSE)?;
                if receipt.version!=1 || receipt.mutation_id!=v.mutation_id || receipt.request_fingerprint!=v.request_fingerprint {return Err(RESPONSE.into());}
                if let Some(sent)=&receipt.result {
                    validate_file_sent(sent,None,&self.member_id)?;
                    if receipt.expires_at_unix_ms.map_or(true,|expires|expires<=observed_at.max(self.prepared_at)) {return Err(RESPONSE.into());}
                } else if receipt.expires_at_unix_ms.is_some() {return Err(RESPONSE.into());}
                json!({"receipt":receipt})
            }
            ConversationCall::FileMetadata(v)=>{
                let metadata:ConversationFileMetadataPageV1=serde_json::from_value(data.get("metadata").cloned().ok_or(RESPONSE)?).map_err(|_|RESPONSE)?;
                let mut ids=std::collections::BTreeSet::new();
                if metadata.version!=1 || metadata.conversation_id!=v.conversation_id || metadata.messages.len()>v.message_ids.len() {return Err(RESPONSE.into());}
                for row in &metadata.messages {
                    if !v.message_ids.contains(&row.message_id) || !ids.insert(&row.message_id) || conversation_file_legacy_body("",&row.files).is_err() {return Err(RESPONSE.into());}
                }
                json!({"metadata":metadata})
            }
            ConversationCall::ContentCapabilities(_) => {
                let value:ConversationContentCapabilitiesV1=serde_json::from_value(data.get("capabilities").cloned().ok_or(RESPONSE)?).map_err(|_|RESPONSE)?;
                if value!=ConversationContentCapabilitiesV1::default() {return Err(RESPONSE.into());}
                serde_json::to_value(value).map_err(|_|RESPONSE)?
            }
            ConversationCall::ContentMessages(v) => {
                let page:ServerConversationContentMessagePageV1=serde_json::from_value(data.get("content_message_page").cloned().ok_or(RESPONSE)?).map_err(|_|RESPONSE)?;
                if page.version!=1 || page.thread_id!=v.thread_id || page.messages.len()>v.limit as usize {return Err(RESPONSE.into());}
                let mut previous=0;
                let mut ids=std::collections::BTreeSet::new();
                for row in &page.messages {
                    row.validate().map_err(|_|RESPONSE)?;
                    if row.message.thread_id!=v.thread_id || !ids.insert(&row.message.message_id) || row.message.thread_sequence<=previous
                        || v.before_thread_sequence.is_some_and(|before|row.message.thread_sequence>=before) {return Err(RESPONSE.into());}
                    previous=row.message.thread_sequence;
                }
                if page.next_before_thread_sequence.is_some() && page.next_before_thread_sequence!=page.messages.first().map(|row|row.message.thread_sequence) {return Err(RESPONSE.into());}
                let parts = page.messages.iter().filter_map(|row| {
                    let id = &row.message.message_id;
                    let value = data.get("message_parts")?.as_object()?.get(id)?;
                    let part = match row.message.author_role_id.as_str() {
                        "framework" => framework_response_part(value),
                        "guest_framework" => guest_framework_response_part(value),
                        _ => None,
                    }?;
                    Some((id.clone(), part))
                });
                history_with_response_parts(&page, parts)
            }
            ConversationCall::ContentPrepare(v)=>{
                let value:ServerConversationContentPrepareResultV1=serde_json::from_value(data.get("result").cloned().ok_or(RESPONSE)?).map_err(|_|RESPONSE)?;
                if value.version!=1 || value.thread_id.len()!=32 || !value.thread_id.bytes().all(|b|b.is_ascii_digit()||(b'a'..=b'f').contains(&b))
                    || matches!(&v.target,ServerConversationMessageTarget::Group {thread_id} | ServerConversationMessageTarget::DirectThread {thread_id}
                        if thread_id!=&value.thread_id) {return Err(RESPONSE.into());}
                json!({"result":value})
            }
            ConversationCall::ContentSend(v)=>{
                let sent:ServerConversationContentMessageSendResultV1=serde_json::from_value(data.get("result").cloned().ok_or(RESPONSE)?).map_err(|_|RESPONSE)?;
                validate_content_sent(&sent,v,&self.member_id)?;
                json!({"result":sent})
            }
            ConversationCall::ContentReceipt(v)=>{
                let receipt:ServerConversationContentMessageReceiptV1=serde_json::from_value(data.get("receipt").cloned().ok_or(RESPONSE)?).map_err(|_|RESPONSE)?;
                if receipt.version!=1 || receipt.mutation_id!=v.mutation_id || self.invocation.arguments["request_fingerprint"]!=receipt.request_fingerprint {return Err(RESPONSE.into());}
                if let Some(sent)=&receipt.result {
                    validate_content_sent(sent,v,&self.member_id)?;
                    if receipt.expires_at_unix_ms.map_or(true,|expires|expires<=observed_at.max(self.prepared_at)) {return Err(RESPONSE.into());}
                } else if receipt.expires_at_unix_ms.is_some() {return Err(RESPONSE.into());}
                json!({"receipt":receipt})
            }
            ConversationCall::Roster(v) => {
                let page=page!(ServerConversationRosterPage,"roster");
                if page.audience != ServerConversationRosterAudience::CurrentProjection || page.workspace_id != self.invocation.workspace_id || page.server_id != self.server_id || page.entries.len()>v.limit as usize
                    || page.entries.iter().any(|entry| v.after_actor_id.as_ref().is_some_and(|after| &entry.actor_id <= after)) {
                    return Err(RESPONSE.into());
                }
                json!({"roster":page})
            }
            ConversationCall::Live(v) => {
                let projection:ConversationLivePollResult=serde_json::from_value(data.get("projection").cloned().ok_or(RESPONSE)?).map_err(|_| RESPONSE)?;
                if projection.epoch != v.epoch {return Err(RESPONSE.into());}
                if let Some(event)=&projection.event {
                    event.validate().map_err(|_| RESPONSE)?;
                    if event.workspace_id != self.invocation.workspace_id || event.conversation_id != v.thread_id {return Err(RESPONSE.into());}
                }
                json!({"projection":projection})
            }
            ConversationCall::Read(v) => {
                let result=page!(ServerConversationReadResult,"result");
                if result.thread_id != v.thread_id || result.last_read_thread_sequence < v.last_read_thread_sequence {return Err(RESPONSE.into());}
                json!({"result":result})
            }
            ConversationCall::Presence(_) => {
                let result=page!(ServerConversationPresenceUpdateResult,"result");
                if result.member_id != self.member_id {return Err(RESPONSE.into());}
                json!({"result":result})
            }
            ConversationCall::Receipt(v) => {
                let receipt=data.get("receipt").ok_or(RESPONSE)?;
                if receipt["mutation_id"] != v.mutation_id || receipt["request_fingerprint"] != self.invocation.arguments["request_fingerprint"]
                    || !receipt.is_object() || receipt.as_object().is_some_and(|row| row.len()!=4) {return Err(RESPONSE.into());}
                let result=receipt.get("result").ok_or(RESPONSE)?;
                let expires=receipt.get("expires_at_unix_ms").ok_or(RESPONSE)?;
                if result.is_null() {
                    if !expires.is_null() {return Err(RESPONSE.into());}
                } else {
                    let sent:ServerConversationMessageSendResult=serde_json::from_value(result.clone()).map_err(|_| RESPONSE)?;
                    sent.validate().map_err(|_| RESPONSE)?;
                    validate_sent(&sent,v,&self.member_id)?;
                    if expires.as_u64().map_or(true,|value| value<=observed_at.max(self.prepared_at)) {return Err(RESPONSE.into());}
                }
                json!({"receipt":receipt})
            }
            ConversationCall::Directory(_) => {
                let page = page!(ServerConversationDirectoryPage, "directory");
                let mut clean = json!({"directory":page});
                if let Some(id) = data.get("current_business_account_id").and_then(visible_business_account_id) {
                    clean["current_business_account_id"] = json!(id);
                }
                clean
            }
            ConversationCall::GuestAiDirectory(_) => {
                let page: ServerConversationGuestAiDirectoryPage = serde_json::from_value(data.clone()).map_err(|_| RESPONSE)?;
                page.validate().map_err(|_| RESPONSE)?; serde_json::to_value(page).map_err(|_| RESPONSE)?
            }
            ConversationCall::Threads(_) => json!({"thread_page":page!(ServerConversationThreadPage, "thread_page")}),
            ConversationCall::Messages(v) => {
                let mut raw = data.get("message_page").cloned().ok_or(RESPONSE)?;
                let mut parts = Vec::new();
                // Legacy hosts inline only Host framework observations. Guest
                // parts come from the content page sidecar, never an inline row.
                for row in raw.get_mut("messages").and_then(Value::as_array_mut).ok_or(RESPONSE)? {
                    let fields = row.as_object_mut().ok_or(RESPONSE)?;
                    if fields.get("author_role_id").and_then(Value::as_str) != Some("framework") { continue; }
                    let observed = Value::Object(RESPONSE_PART_FIELDS.into_iter()
                        .filter_map(|key| fields.remove(key).map(|value| (key.to_owned(), value)))
                        .collect());
                    if let Some(part) = framework_response_part(&observed) {
                        parts.push((fields.get("message_id").and_then(Value::as_str).ok_or(RESPONSE)?.to_owned(), part));
                    }
                }
                let page: ServerConversationMessagePage = serde_json::from_value(raw).map_err(|_| RESPONSE)?;
                page.validate().map_err(|_| RESPONSE)?;
                if page.thread_id != v.thread_id || page.messages.iter().any(|m| v.before_thread_sequence.is_some_and(|before| m.thread_sequence >= before)) { return Err(RESPONSE.into()); }
                history_with_response_parts(page, parts)
            }
            ConversationCall::Members(v) => {
                let page = page!(ServerConversationThreadMembersPage, "member_page");
                if page.thread_id != v.thread_id { return Err(RESPONSE.into()); }
                json!({"member_page":page})
            }
            ConversationCall::Send(v) => {
                let sent = page!(ServerConversationMessageSendResult, "result");
                validate_sent(&sent,v,&self.member_id)?;
                json!({"result":sent})
            }
        };
        Ok(json!({"content_id":result.content_id,"action":result.action,"data":clean}))
    }

    fn validate_session_result(&self, result: &Value) -> Result<(), ClientError> {
        use ConversationSessionStateV1::{Closed, Open};
        let workspace = &self.invocation.workspace_id;
        let summary = |row: &ConversationSessionSummaryV1, state| {
            validate_session_ref(&row.session, workspace).is_ok()
                && matches!(&row.target, ConversationSessionTargetV1::Member { member_id } if hex_id(member_id, 32).is_ok())
                && validate_conversation_session_title(&row.title).is_ok_and(|title| title == row.title)
                && row.revision > 0 && row.created_at_unix_ms > 0 && row.updated_at_unix_ms >= row.created_at_unix_ms
                && row.state == state
                && (state == Open || !(row.capabilities.send || row.capabilities.rename || row.capabilities.close))
        };
        if let ConversationCall::SessionList(request) = &self.call {
            let page: ConversationSessionPageV1 = serde_json::from_value(result.clone()).map_err(|_| RESPONSE)?;
            let mut after = request.cursor.as_deref();
            for row in &page.sessions {
                let id = row.session.conversation_id.as_str();
                if !summary(row, request.state) || after.is_some_and(|cursor| cursor >= id) {
                    return Err(RESPONSE.into());
                }
                after = Some(id);
            }
            if page.next_cursor.as_deref().is_some_and(|cursor| page.sessions.is_empty() || Some(cursor) != after) {
                return Err(RESPONSE.into());
            }
            return Ok(());
        }
        let receipt: ConversationSessionMutationReceiptV1 = serde_json::from_value(result.clone()).map_err(|_| RESPONSE)?;
        let row = &receipt.session;
        let valid = match &self.call {
            ConversationCall::SessionCreate(v) => summary(row, Open) && receipt.mutation_id == v.mutation_id &&
                row.target == v.target && row.title == v.title.trim() && row.revision == 1,
            ConversationCall::SessionRename(v) => summary(row, Open) && receipt.mutation_id == v.mutation_id &&
                row.session == v.session && row.title == v.title.trim() && row.revision.checked_sub(1) == Some(v.expected_revision),
            ConversationCall::SessionClose(v) => summary(row, Closed) && receipt.mutation_id == v.mutation_id &&
                row.session == v.session && row.revision.checked_sub(1) == Some(v.expected_revision),
            _ => false,
        };
        if valid { Ok(()) } else { Err(RESPONSE.into()) }
    }
}

fn validate_session_ref(value: &ConversationSessionRefV1, workspace: &str) -> Result<(), &'static str> {
    if value.authority != ConversationSessionAuthorityV1::Server || value.source_workspace_id != workspace {
        return Err(INVALID);
    }
    hex_id(&value.conversation_id, 32)
}

fn hex_id(value:&str,length:usize)->Result<(),&'static str> {
    if value.len()==length && value.bytes().all(|b|b.is_ascii_digit()||(b'a'..=b'f').contains(&b)) {Ok(())} else {Err(INVALID)}
}
fn file_send_invocation(value:&ServerConversationFileSendArgumentsV1,session:&RemoteAuthenticatedSession,now:u64)
    ->Result<WorkspaceRemoteCapabilityInvokeRequest,&'static str> {
    let body=conversation_file_legacy_body(&value.text,&value.files).map_err(|_|INVALID)?;
    let mut original=send_invocation(&Send {mutation_id:value.mutation_id.clone(),target:value.target.clone(),reply_to_message_id:value.reply_to_message_id.clone(),body_text:body},session,now)?;
    original.action=CONVERSATION_FILE_SEND_ACTION.into();original.arguments=serde_json::to_value(value).map_err(|_|INVALID)?;
    original.validate().map_err(|_|INVALID)?;Ok(original)
}
fn validate_file_sent(sent:&ServerConversationFileMessageSendResultV1,value:Option<&ServerConversationFileSendArgumentsV1>,member:&str)->Result<(),ClientError> {
    if sent.version!=1 || sent.message.author_member_id!=member || conversation_file_legacy_body("",&sent.files).is_err() {return Err(RESPONSE.into());}
    let legacy=ServerConversationMessageSendResult {thread:sent.thread.clone(),message:sent.message.clone()};
    legacy.validate().map_err(|_|RESPONSE)?;
    if let Some(value)=value {
        if sent.files!=value.files {return Err(RESPONSE.into());}
        let body=conversation_file_legacy_body(&value.text,&value.files).map_err(|_|RESPONSE)?;
        validate_sent(&legacy,&Send {mutation_id:value.mutation_id.clone(),target:value.target.clone(),reply_to_message_id:value.reply_to_message_id.clone(),body_text:body},member)?;
    }
    Ok(())
}

fn send_invocation(value:&Send,session:&RemoteAuthenticatedSession,now:u64)
    -> Result<WorkspaceRemoteCapabilityInvokeRequest,&'static str> {
    let native=ServerConversationSessionRequest {workspace_id:session.workspace_id.clone(),session_id:session.session_id.clone(),
        member_id:session.member_id.clone().ok_or(INVALID)?,session_policy_generation:session.policy_generation};
    let typed=ServerConversationMessageSendRequest {session:native,mutation_id:value.mutation_id.clone(),target:value.target.clone(),
        reply_to_message_id:value.reply_to_message_id.clone(),body_text:value.body_text.clone(),created_at_unix_ms:now};
    typed.validate().map_err(|_|INVALID)?;
    let invocation=WorkspaceRemoteCapabilityInvokeRequest {workspace_id:session.workspace_id.clone(),content_id:"server.conversation".into(),
        action:"conversation.message_send".into(),effect:RemoteRequestEffect::Mutation,idempotency_key:Some(value.mutation_id.clone()),
        arguments:json!({"mutation_id":value.mutation_id,"target":value.target,"reply_to_message_id":value.reply_to_message_id,"body_text":value.body_text})};
    invocation.validate().map_err(|_|INVALID)?;
    Ok(invocation)
}
fn content_send_invocation(value:&ContentSend,session:&RemoteAuthenticatedSession,now:u64)
    ->Result<WorkspaceRemoteCapabilityInvokeRequest,&'static str> {
    let mut original=send_invocation(&value.legacy(),session,now)?;
    value.content.validate_message().map_err(|_|INVALID)?;
    if value.body_text!=value.content.legacy_body() {return Err(INVALID);}
    original.action=CONVERSATION_CONTENT_SEND_ACTION.into();original.arguments["content"]=serde_json::to_value(&value.content).map_err(|_|INVALID)?;
    original.validate().map_err(|_|INVALID)?;Ok(original)
}
fn validate_content_sent(sent:&ServerConversationContentMessageSendResultV1,value:&ContentSend,member:&str)->Result<(),ClientError> {
    if sent.version!=1 || sent.message.content!=value.content {return Err(RESPONSE.into());}
    sent.message.validate().map_err(|_|RESPONSE)?;
    let legacy=ServerConversationMessageSendResult {thread:sent.thread.clone(),message:sent.message.message.clone()};
    legacy.validate().map_err(|_|RESPONSE)?;validate_sent(&legacy,&value.legacy(),member)
}

fn validate_sent(sent:&ServerConversationMessageSendResult,v:&Send,member_id:&str) -> Result<(),ClientError> {
    if sent.message.author_member_id != member_id || sent.message.body_text != v.body_text
        || sent.message.reply_to_message_id != v.reply_to_message_id {return Err(RESPONSE.into());}
    let matches=match &v.target {
        ServerConversationMessageTarget::PublicRoom => sent.thread.kind==ServerConversationThreadKind::PublicRoom,
        ServerConversationMessageTarget::DirectMember {member_id} => sent.thread.kind==ServerConversationThreadKind::Direct && sent.thread.peer_member_id.as_deref()==Some(member_id),
        ServerConversationMessageTarget::DirectThread {thread_id} => sent.thread.kind==ServerConversationThreadKind::Direct && sent.thread.thread_id==*thread_id,
        ServerConversationMessageTarget::Group {thread_id} => sent.thread.kind==ServerConversationThreadKind::Group && sent.thread.thread_id==*thread_id,
    };
    if !matches {return Err(RESPONSE.into());} Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn conversation_files_use_independent_actions_and_exact_readonly_receipts() {
        let file=ConversationFileAttachmentV1 {file_ref:ConversationFileRefV1 {version:1,file_id:"a".repeat(32),sha256:"b".repeat(64),
            byte_length:0,mime_type:"text/plain".into()},display_name:"empty.txt".into()};
        let original=ServerConversationFileSendArgumentsV1 {mutation_id:"7".repeat(32),target:ServerConversationMessageTarget::PublicRoom,
            reply_to_message_id:None,text:"note".into(),files:vec![file]};
        let call=ConversationCall::FileSend(original.clone());
        let send=call.prepare(&session(),2).unwrap();
        assert_eq!(send.invocation.action,CONVERSATION_FILE_SEND_ACTION);
        assert!(send.invocation.arguments.get("content").is_none());
        assert_eq!(call.pending_message_id(),Some(original.mutation_id.as_str()));
        let receipt=ConversationCall::FileReceipt(ConversationFileReceiptArgumentsV1 {mutation_id:original.mutation_id.clone(),
            request_fingerprint:pdi_relay_canonical_sha256(&send.invocation).unwrap()});
        let mut readonly=session();readonly.granted_capabilities=vec!["conversation.read".into()];
        assert!(call.prepare(&readonly,3).is_err());
        let query=receipt.prepare(&readonly,3).unwrap();
        assert_eq!(query.invocation.effect,RemoteRequestEffect::ReadOnly);assert!(query.request.idempotency.is_none());
        assert_eq!(query.invocation.arguments["request_fingerprint"],send.request.idempotency.as_ref().unwrap().request_fingerprint);
        let missing=json!({"receipt":{"version":1,"mutation_id":original.mutation_id,"request_fingerprint":query.invocation.arguments["request_fingerprint"],"result":null,"expires_at_unix_ms":null}});
        assert!(query.decode_at(response(&query,missing.clone()),3).is_ok());
        let mut wrong=missing;wrong["receipt"]["request_fingerprint"]=json!("f".repeat(64));
        assert!(query.decode_at(response(&query,wrong),3).is_err());
        let caps=ConversationCall::FileCapabilities(Empty {}).prepare(&readonly,3).unwrap();
        let decoded=caps.decode_at(response(&caps,json!({"capabilities":ConversationFilesCapabilitiesV1::default()})),3).unwrap();
        assert_eq!(decoded["data"]["capabilities"]["capability"],CONVERSATION_FILES_CAPABILITY);
    }
    #[test]
    fn conversation_media_extensions_are_readonly_exact_and_do_not_change_original_actions() {
        assert!(mobile_server_member_operation("conversation.content_capabilities").is_none());
        let caps=ConversationCall::ContentCapabilities(Empty {}).prepare(&session(),2).unwrap();
        assert_eq!(caps.invocation.effect,RemoteRequestEffect::ReadOnly);
        assert!(caps.request.idempotency.is_none());
        assert!(caps.decode_at(response(&caps,json!({"capabilities":ConversationContentCapabilitiesV1::default()})),2).is_ok());
        let mut bad=serde_json::to_value(ConversationContentCapabilitiesV1::default()).unwrap();bad["max_parts"]=json!(41);
        assert!(caps.decode_at(response(&caps,json!({"capabilities":bad})),2).is_err());
        let mut denied=session();denied.granted_capabilities=vec!["conversation.write".into()];
        assert!(ConversationCall::ContentCapabilities(Empty {}).prepare(&denied,2).is_err());
        let content:ConversationContentV1=serde_json::from_value(json!({"version":1,"parts":[{"kind":"attachment","part_id":"image","attachment":{
            "media_ref":{"version":1,"media_id":"a".repeat(32),"sha256":"b".repeat(64),"byte_length":6,"mime_type":"image/gif","width":120,"height":100,"animated":true},
            "display_name":"sticker.gif","metadata":{"sticker":{"id":"sticker-id","tags":["agree"]}}}}]})).unwrap();
        let page=json!({"version":1,"thread_id":"7".repeat(32),"messages":[{"message":{"message_id":"8".repeat(32),"thread_id":"7".repeat(32),"author_member_id":"6".repeat(32),
            "author_display_name":"Self","author_role_id":"member","author_role_label":"Member","author_role_kind":"member",
            "reply_to_message_id":null,"body_text":content.legacy_body(),"thread_sequence":1,"workspace_event_sequence":1,"created_at_unix_ms":2},"content":content}],"next_before_thread_sequence":null});
        let history=ConversationCall::ContentMessages(Messages {thread_id:"7".repeat(32),before_thread_sequence:None,limit:1}).prepare(&session(),2).unwrap();
        let decoded=history.decode_at(response(&history,json!({"content_message_page":page})),2).unwrap();
        assert_eq!(decoded["data"]["message_page"],page);
        assert!(decoded["data"].get("content_message_page").is_none());
        let mut wrong=page;wrong["thread_id"]=json!("9".repeat(32));
        assert!(history.decode_at(response(&history,json!({"content_message_page":wrong})),2).is_err());
    }
    #[test]
    fn conversation_history_binds_optional_response_parts_to_exact_framework_rows() {
        let id = "a".repeat(32);
        let member_id = "b".repeat(32);
        let thread = "7".repeat(32);
        let message = json!({"message_id":id,"thread_id":thread,"author_member_id":"6".repeat(32),
            "author_display_name":"Framework","author_role_id":"framework","author_role_label":"Framework","author_role_kind":"member",
            "reply_to_message_id":null,"body_text":"part","thread_sequence":1,"workspace_event_sequence":1,"created_at_unix_ms":2});
        let mut member = message.clone();
        member["message_id"] = json!(member_id);
        member["author_role_id"] = json!("member");
        member["thread_sequence"] = json!(2);
        member["workspace_event_sequence"] = json!(2);
        member["reply_to_message_id"] = json!(id);
        let content = json!({"version":1,"parts":[{"kind":"text","part_id":"text","text":"part"}]});
        let page = json!({"version":1,"thread_id":thread,"messages":[{"message":message,"content":content},
            {"message":member,"content":content}],"next_before_thread_sequence":null});
        let meta = json!({"response_id":"private-opaque-id","response_ordinal":1,"response_segment_count":2,
            "response_delivery_status":"publication_uncertain","response_error_code":null});
        let mut attempted = meta.clone();
        attempted["body_text"] = json!("never project this");
        let call = Messages {thread_id:thread.clone(),before_thread_sequence:None,limit:2};
        let history = ConversationCall::ContentMessages(call.clone()).prepare(&session(),2).unwrap();
        let decoded = history.decode_at(response(&history,json!({"content_message_page":page,
            "message_parts":{(id.clone()):attempted,(member_id.clone()):meta,("c".repeat(32)):meta}})),2).unwrap();
        assert_eq!(decoded["data"]["message_page"], page);
        assert_eq!(decoded["data"]["message_parts"], json!({(id.clone()):meta}));
        assert_eq!(decoded["data"]["message_page"]["messages"][1]["message"]["reply_to_message_id"],id);
        for bad in [json!({"response_id":"split","response_ordinal":2,"response_segment_count":2}),
            json!({"response_id":"split","response_ordinal":0,"response_segment_count":2,"response_delivery_status":"pending"})] {
            let decoded = history.decode_at(response(&history,json!({"content_message_page":page,"message_parts":{(id.clone()):bad}})),2).unwrap();
            assert!(decoded["data"].get("message_parts").is_none());
            assert_eq!(decoded["data"]["message_page"],page);
        }
        let old = history.decode_at(response(&history,json!({"content_message_page":page})),2).unwrap();
        assert!(old["data"].get("message_parts").is_none());
        let mut inline = message.clone();
        inline.as_object_mut().unwrap().extend(meta.as_object().unwrap().clone());
        let legacy = ConversationCall::Messages(call).prepare(&session(),2).unwrap();
        let legacy_page = json!({"thread_id":thread,"messages":[inline,member],"next_before_thread_sequence":null});
        let decoded = legacy.decode_at(response(&legacy,json!({"message_page":legacy_page})),2).unwrap();
        assert_eq!(decoded["data"]["message_page"]["messages"][0],message);
        assert_eq!(decoded["data"]["message_parts"], json!({(id):meta}));
        let mut invalid = legacy_page;
        invalid["messages"][0]["other_private_field"] = json!("not a known observation");
        assert!(legacy.decode_at(response(&legacy,json!({"message_page":invalid})),2).is_err());
    }

    #[test]
    fn conversation_history_projects_strict_guest_parts_only_from_admitted_content_rows() {
        let thread = "7".repeat(32);
        let guest_id = "a".repeat(32);
        let member_id = "b".repeat(32);
        let group = "d".repeat(32);
        let guest = json!({"message_id":guest_id,"thread_id":thread,"author_member_id":"5".repeat(32),
            "author_display_name":"Guest Beichen","author_role_id":"guest_framework","author_role_label":"Guest Beichen",
            "author_role_kind":"custom","reply_to_message_id":null,"body_text":"Opening line\n","thread_sequence":9,
            "workspace_event_sequence":12,"created_at_unix_ms":2});
        let mut member = guest.clone();
        member["message_id"] = json!(member_id);
        member["author_role_id"] = json!("member");
        member["thread_sequence"] = json!(10);
        member["workspace_event_sequence"] = json!(13);
        let content = json!({"version":1,"parts":[{"kind":"text","part_id":"text","text":"Opening line\n"}]});
        let page = json!({"version":1,"thread_id":thread,"messages":[{"message":guest,"content":content},
            {"message":member,"content":content}],"next_before_thread_sequence":9});
        let part = json!({"response_id":group,"response_ordinal":1,"response_segment_count":3,"response_delivery_status":"delivered"});
        let call = Messages { thread_id: thread.clone(), before_thread_sequence: Some(11), limit: 2 };
        let history = ConversationCall::ContentMessages(call.clone()).prepare(&session(),2).unwrap();
        let read = |parts: Value| history.decode_at(response(&history,
            json!({"content_message_page":page,"message_parts":parts})),2).unwrap();
        let mut extra = part.clone();
        extra["body_text"] = json!("must not replace the body");
        extra["response_error_code"] = json!("host-only");
        let observed = read(json!({(guest_id.clone()):extra,(member_id):part,("c".repeat(32)):part}));
        assert_eq!(observed["data"]["message_page"], page);
        assert_eq!(observed["data"]["message_parts"], json!({(guest_id.clone()):part}));
        for (field, value) in [
            ("response_id", json!("resp_private")),
            ("response_id", json!(group.to_ascii_uppercase())),
            ("response_ordinal", json!(3)),
            ("response_ordinal", json!("1")),
            ("response_segment_count", json!(1)),
            ("response_segment_count", json!(41)),
            ("response_delivery_status", json!("publication_uncertain")),
            ("response_delivery_status", Value::Null),
        ] {
            let mut bad = part.clone();
            bad[field] = value;
            let decoded = read(json!({(guest_id.clone()):bad}));
            assert!(decoded["data"].get("message_parts").is_none());
            assert_eq!(decoded["data"]["message_page"], page);
        }
        let mut wrong_cursor = page.clone();
        wrong_cursor["next_before_thread_sequence"] = json!(10);
        assert!(history.decode_at(response(&history,json!({"content_message_page":wrong_cursor})),2).is_err());

        let legacy = ConversationCall::Messages(call).prepare(&session(),2).unwrap();
        let plain_page = json!({"thread_id":thread,"messages":[guest,member],"next_before_thread_sequence":9});
        let decoded = legacy.decode_at(response(&legacy,json!({"message_page":plain_page,
            "message_parts":{(guest_id):part}})),2).unwrap();
        assert_eq!(decoded["data"]["message_page"], plain_page);
        assert!(decoded["data"].get("message_parts").is_none());
    }

    #[test]
    fn conversation_media_human_content_send_and_receipt_bind_original_full_invocation() {
        let content:ConversationContentV1=serde_json::from_value(json!({"version":1,"parts":[{"kind":"attachment","part_id":"image","attachment":{
            "media_ref":{"version":1,"media_id":"a".repeat(32),"sha256":"b".repeat(64),"byte_length":6,"mime_type":"image/gif","width":120,"height":100,"animated":true},
            "display_name":"sticker.gif","metadata":{"sticker":{"id":"sticker-id","tags":["agree"]}}}}]})).unwrap();
        let original=ContentSend {mutation_id:"7".repeat(32),target:ServerConversationMessageTarget::PublicRoom,reply_to_message_id:None,
            body_text:content.legacy_body(),content};
        let send=ConversationCall::ContentSend(original.clone()).prepare(&session(),2).unwrap();
        assert_eq!(send.invocation.effect,RemoteRequestEffect::Mutation);
        assert_eq!(send.invocation.action,CONVERSATION_CONTENT_SEND_ACTION);
        assert_eq!(ConversationCall::ContentSend(original.clone()).pending_message_id(),Some(original.mutation_id.as_str()));
        let call=ConversationCall::ContentReceipt(original.clone());
        let receipt=call.prepare(&session(),3).unwrap();
        assert_eq!(receipt.invocation.arguments["request_fingerprint"],send.request.idempotency.as_ref().unwrap().request_fingerprint);
        assert_eq!(receipt.invocation.effect,RemoteRequestEffect::ReadOnly);assert!(receipt.request.idempotency.is_none());
        let mut readonly=session();readonly.granted_capabilities=vec!["conversation.read".into()];
        assert!(ConversationCall::ContentSend(original.clone()).prepare(&readonly,3).is_err());
        assert_eq!(call.prepare(&readonly,3).unwrap().invocation.arguments,receipt.invocation.arguments);
        let missing=json!({"receipt":{"version":1,"mutation_id":original.mutation_id,"request_fingerprint":receipt.invocation.arguments["request_fingerprint"],"result":null,"expires_at_unix_ms":null}});
        assert!(call.resolved_mutation(&receipt.decode_at(response(&receipt,missing.clone()),3).unwrap()).is_none());
        let mut wrong=missing;wrong["receipt"]["request_fingerprint"]=json!("f".repeat(64));
        assert!(receipt.decode_at(response(&receipt,wrong),3).is_err());
        let prepare=ConversationCall::ContentPrepare(ContentPrepare {mutation_id:original.mutation_id,target:ServerConversationMessageTarget::PublicRoom});
        assert!(prepare.pending_message_id().is_none());assert_eq!(prepare.prepare(&session(),2).unwrap().invocation.effect,RemoteRequestEffect::Mutation);
        assert!(prepare.prepare(&readonly,3).is_err());
    }
    fn session() -> RemoteAuthenticatedSession {
        RemoteAuthenticatedSession {schema_version:REMOTE_AUTH_SESSION_SCHEMA_VERSION,session_id:"1".repeat(32),kind:RemoteAuthenticatedSessionKind::ServerMember,
            server_id:Some("2".repeat(32)),workspace_id:"3".repeat(32),person_id:"4".repeat(64),device_id:"5".repeat(32),member_id:Some("6".repeat(32)),
            granted_capabilities:vec!["conversation.presence".to_owned(),"conversation.read".to_owned(),"conversation.write".to_owned()],policy_generation:1,created_at_unix_ms:1,idle_expires_at_unix_ms:1000,expires_at_unix_ms:2000}
    }
    fn response(call: &PreparedCall, data: Value) -> RemoteWireResponse {
        RemoteWireResponse::Session {response:Box::new(RemoteResponseEnvelope {protocol_version:call.request.protocol_version,
            trace:call.request.trace.clone(),request_id:call.request.request_id.clone(),server_time_unix_ms:2,
            outcome:RemoteResponseOutcome::Succeeded {data:json!({"content_id":call.invocation.content_id,"action":call.invocation.action,"data":data})},
            idempotency:call.request.idempotency.as_ref().map(|item|
                IdempotencyResult::new(item.key.clone(), IdempotencyResultOrigin::Executed).unwrap())})}
    }
    #[test]
    fn only_fixed_actions_and_no_caller_session() {
        for action in ["conversation.group_create", "conversation.group_dissolve", "workspace.raw", "conversation.guest_ai_pull"] {
            assert!(serde_json::from_value::<ConversationCall>(json!({"action":action,"arguments":{}})).is_err());
        }
        assert!(serde_json::from_value::<ConversationCall>(json!({"action":"conversation.directory","arguments":{"limit":10,"session":{}}})).is_err());
    }
    #[test]
    fn session_mutation_replay_keeps_exact_arguments_and_rejects_wrong_source_receipt() {
        let mutation = "7".repeat(32);
        let target = json!({"kind":"member","member_id":"8".repeat(32)});
        let call: ConversationCall = serde_json::from_value(json!({
            "action":"conversation.session_create",
            "arguments":{"mutation_id":mutation,"target":target,"title":"First"}
        })).unwrap();
        let source = session();
        let first = call.prepare(&source, 2).unwrap();
        let replay = call.prepare(&source, 3).unwrap();
        assert_eq!(first.invocation.arguments, replay.invocation.arguments);
        assert_eq!(first.request.idempotency, replay.request.idempotency);
        let mut read_only = source.clone();
        read_only.granted_capabilities.retain(|capability| capability != "conversation.write");
        assert!(call.prepare(&read_only, 2).is_err());
        let mut result = json!({"result":{
            "mutation_id":mutation,
            "session":{
                "session":{"authority":"server","source_workspace_id":source.workspace_id,"conversation_id":"9".repeat(32)},
                "target":target,"title":"First","state":"open","revision":1,"created_at_unix_ms":2,"updated_at_unix_ms":2,
                "capabilities":{"send":true,"rename":true,"close":true}
            }
        }});
        assert!(first.decode_at(response(&first, result.clone()), 3).is_ok());
        result["result"]["session"]["session"]["source_workspace_id"] = json!("f".repeat(32));
        assert!(first.decode_at(response(&first, result), 3).is_err());
    }
    #[test]
    fn explicit_direct_thread_is_not_rewritten_to_a_default_member_target() {
        let thread = "9".repeat(32);
        let target = json!({"kind":"direct_thread","thread_id":thread});
        let call: ConversationCall = serde_json::from_value(json!({
            "action":"conversation.message_send",
            "arguments":{"mutation_id":"7".repeat(32),"target":target,"reply_to_message_id":null,"body_text":"synthetic"}
        })).unwrap();
        let sent = call.prepare(&session(), 2).unwrap();
        assert_eq!(sent.invocation.arguments["target"], target);
        let mut invalid = sent.invocation.arguments;
        invalid["target"]["member_id"] = json!("8".repeat(32));
        assert!(serde_json::from_value::<ConversationCall>(json!({"action":"conversation.message_send","arguments":invalid})).is_err());
    }
    #[test]
    fn receipt_is_readonly_reconstructs_original_hash_and_never_settles_missing_or_mismatched() {
        let original=Send {mutation_id:"7".repeat(32),target:ServerConversationMessageTarget::PublicRoom,
            reply_to_message_id:None,body_text:"synthetic".into()};
        let sent=ConversationCall::Send(original.clone()).prepare(&session(),2).unwrap();
        let receipt=ConversationCall::Receipt(original.clone());
        let prepared=receipt.prepare(&session(),3).unwrap();
        let mut readonly=session();readonly.granted_capabilities=vec!["conversation.read".into()];
        assert!(ConversationCall::Send(original.clone()).prepare(&readonly,3).is_err());
        assert_eq!(receipt.prepare(&readonly,3).unwrap().invocation.arguments,prepared.invocation.arguments);
        assert_eq!(prepared.invocation.effect,RemoteRequestEffect::ReadOnly);
        assert!(prepared.request.idempotency.is_none());
        assert_eq!(prepared.invocation.arguments["request_fingerprint"],sent.request.idempotency.unwrap().request_fingerprint);
        assert_eq!(prepared.invocation.action,"conversation.message_receipt");
        assert!(receipt.mutation_id().is_none());
        let data=json!({"receipt":{"mutation_id":original.mutation_id,"request_fingerprint":prepared.invocation.arguments["request_fingerprint"],
            "result":null,"expires_at_unix_ms":null}});
        let result=prepared.decode_at(response(&prepared,data.clone()),3).unwrap();
        assert!(receipt.resolved_mutation(&result).is_none());
        for field in ["mutation_id","request_fingerprint"] {
            let mut wrong=data.clone();wrong["receipt"][field]=json!("f".repeat(if field=="mutation_id" {32} else {64}));
            assert!(prepared.decode_at(response(&prepared,wrong),3).is_err());
        }
        let mut wrong=data.clone();wrong["receipt"]["expires_at_unix_ms"]=json!(1);
        assert!(prepared.decode_at(response(&prepared,wrong),3).is_err());
        let mut later=session();later.session_id="f".repeat(32);later.policy_generation=2;
        assert_eq!(receipt.prepare(&later,4).unwrap().invocation.arguments,prepared.invocation.arguments);
        let sent=json!({"thread":{"thread_id":"8".repeat(32),"kind":"public_room","display_name":"Room","peer_member_id":null,
            "peer_role_id":null,"peer_role_label":null,"latest_thread_sequence":1,"latest_workspace_event_sequence":1,
            "last_read_thread_sequence":1,"unread_count":0,"last_message_preview":"synthetic","updated_at_unix_ms":2},
            "message":{"message_id":"9".repeat(32),"thread_id":"8".repeat(32),"author_member_id":"6".repeat(32),
            "author_display_name":"Self","author_role_id":"member","author_role_label":"Member","author_role_kind":"member",
            "reply_to_message_id":null,"body_text":"synthetic","thread_sequence":1,"workspace_event_sequence":1,"created_at_unix_ms":2}});
        let mut found=data.clone();found["receipt"]["result"]=sent;found["receipt"]["expires_at_unix_ms"]=json!(1000);
        let decoded=prepared.decode_at(response(&prepared,found.clone()),3).unwrap();
        assert_eq!(receipt.resolved_mutation(&decoded),Some(original.mutation_id.as_str()));
        for field in ["author_member_id","body_text","reply_to_message_id"] {
            let mut wrong=found.clone();wrong["receipt"]["result"]["message"][field]=json!("f".repeat(32));
            assert!(prepared.decode_at(response(&prepared,wrong),3).is_err());
        }
        let mut expired=found.clone();expired["receipt"]["expires_at_unix_ms"]=json!(3);
        assert!(prepared.decode_at(response(&prepared,expired),3).is_err());
        assert!(prepared.decode_at(response(&prepared,found.clone()),1000).is_err(),"expiry during transit remains unknown");
        let mut wrong=found;wrong["receipt"]["result"]["thread"]["kind"]=json!("group");
        assert!(prepared.decode_at(response(&prepared,wrong),3).is_err());
    }
    #[test]
    fn round2_actions_require_exact_granted_capabilities_not_the_requested_union() {
        let calls=[ConversationCall::Directory(Directory {after_member_id:None,limit:1}),
            ConversationCall::Presence(Presence {mutation_id:"7".repeat(32),presence:None}),
            ConversationCall::Read(Read {mutation_id:"8".repeat(32),thread_id:"9".repeat(32),last_read_thread_sequence:1}),
            ConversationCall::Send(Send {mutation_id:"a".repeat(32),target:ServerConversationMessageTarget::PublicRoom,
                reply_to_message_id:None,body_text:"synthetic".into()})];
        for call in calls {
            let spec=mobile_server_member_operation(call.action()).unwrap();
            let mut allowed=session();allowed.granted_capabilities=vec![spec.required_capability.into()];
            let prepared=call.prepare(&allowed,2).unwrap();
            assert_eq!(prepared.invocation.effect,spec.effect);
            assert_eq!(prepared.invocation.content_id,spec.content_id);
            allowed.granted_capabilities=mobile_server_member_capabilities().into_iter().filter(|cap|cap!=spec.required_capability).collect();
            assert_eq!(call.prepare(&allowed,2).err(),Some("remote.capability_forbidden"));
        }
        let mut only_write=session();only_write.granted_capabilities=vec!["conversation.write".into()];
        assert!(ConversationCall::Presence(Presence {mutation_id:"b".repeat(32),presence:None}).prepare(&only_write,2).is_err());
    }
    #[test]
    fn fixed_live_and_state_maintenance_are_bounded_and_cannot_release_pending_messages() {
        for epoch in ["", "has space", "has\nnewline"] {
            assert!(ConversationCall::Live(Live {thread_id:"7".repeat(32),epoch:epoch.into()}).prepare(&session(),2).is_err());
        }
        let live=ConversationCall::Live(Live {thread_id:"7".repeat(32),epoch:"safe-epoch".into()}).prepare(&session(),2).unwrap();
        assert!(live.decode(response(&live,json!({"projection":{"epoch":"other","event":null}}))).is_err());
        assert!(live.decode(response(&live,json!({"projection":{"epoch":"safe-epoch","event":null}}))).is_ok());
        let read=ConversationCall::Read(Read {mutation_id:"8".repeat(32),thread_id:"7".repeat(32),last_read_thread_sequence:2});
        assert!(read.prepare(&session(),2).unwrap().request.idempotency.is_some());
        assert!(read.pending_message_id().is_none());
        assert!(read.resolved_mutation(&json!({})).is_none());
        let presence=ConversationCall::Presence(Presence {mutation_id:"9".repeat(32),presence:None});
        assert!(presence.prepare(&session(),2).unwrap().request.idempotency.is_some());
        assert!(presence.pending_message_id().is_none());
    }
    #[test]
    fn server_hex32_is_distinct_from_pdi_uuid_and_guest_actor_target_is_unchanged() {
        let call = |id: &str| serde_json::from_value::<ConversationCall>(json!({"action":"conversation.message_send","arguments":{
            "mutation_id":id,"target":{"kind":"direct_member","member_id":"a".repeat(32)},"body_text":"synthetic"}})).unwrap();
        assert!(call("00112233-4455-6677-8899-aabbccddeeff").prepare(&session(),2).is_err());
        let prepared=call(&"7".repeat(32)).prepare(&session(),2).unwrap();
        assert_eq!(prepared.invocation.idempotency_key,Some("7".repeat(32)));
        assert_eq!(prepared.request.idempotency.as_ref().unwrap().key,"7".repeat(32));
        assert_eq!(prepared.invocation.arguments["target"]["member_id"],"a".repeat(32));
        assert!(prepared.decode(response(&prepared,json!({}))).is_err(),"missing mutation idempotency cannot confirm success");
    }
    #[test]
    fn directory_invalid_optional_business_id_is_omitted_without_losing_directory() {
        let call=ConversationCall::Directory(Directory {after_member_id:None,limit:10}).prepare(&session(),2).unwrap();
        let directory=json!({"members":[],"next_after_member_id":null,"public_history_visibility":"all_active_members"});
        for invalid in [json!(null),json!(42),json!(""),json!("x".repeat(129)),json!("bad\nidentifier"),
            json!("\u{feff}"),json!("\u{feff}\u{00a0}\u{3000}"),json!("bad\u{007f}identifier"),json!("\u{1f642}".repeat(129))] {
            let result=call.decode(response(&call,json!({"directory":directory,"current_business_account_id":invalid}))).unwrap();
            assert!(result["data"].get("current_business_account_id").is_none());
            assert_eq!(result["data"]["directory"],directory);
        }
        for valid in ["A visible business account".to_owned(),"\u{0085}".to_owned(),"prefix\u{009f}suffix".to_owned(),
            " \u{0085} ".to_owned(),"\u{feff} retained \u{3000}".to_owned(),"\u{1f642}".repeat(128)] {
            let result=call.decode(response(&call,json!({"directory":directory,"current_business_account_id":valid}))).unwrap();
            assert_eq!(result["data"]["current_business_account_id"],valid);
            assert_eq!(result["data"]["directory"],directory);
        }
        let mut wrong=response(&call,json!({"directory":directory}));
        if let RemoteWireResponse::Session {response}=&mut wrong {response.request_id="9".repeat(32);}
        assert!(call.decode(wrong).is_err());
    }
}
