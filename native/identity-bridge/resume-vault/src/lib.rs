//! Concrete, opaque JNI recovery vault. No root-key/capsule export or injectable callback exists.
#[cfg(all(target_os="android",feature="host-resume-tests"))]
compile_error!("The test-only memory protector must never enter an Android binary");

use serde_json::{Value,json};
use yichen_identity::{FormalIdentityPackageService,IdentityCrypto,SecretInput,UnlockedFormalIdentity};
use zeroize::Zeroizing;
#[cfg(target_os="android")]
use std::ffi::c_void;

pub type Result<T> = std::result::Result<T,String>;
const MAGIC: &[u8;8] = b"YCHMVLT1";
const MAX_BYTES: usize = 8192;
pub struct MobileResumeVault {
    #[cfg(target_os="android")]
    context:usize,
    #[cfg(feature="host-resume-tests")]
    test:std::sync::Mutex<TestState>,
}

#[cfg(target_os="android")]
unsafe extern "C" {
    fn yichen_mobile_resume_vault_new(env:*mut c_void,object:*mut c_void)->*mut c_void;
    fn yichen_mobile_resume_vault_drop(context:*mut c_void);
    fn yichen_mobile_resume_vault_seal(context:*mut c_void,id:*const u8,id_size:usize,expiry:u64,material:*const u8,size:usize)->i32;
    fn yichen_mobile_resume_vault_open(context:*mut c_void,output:*mut u8,capacity:usize,written:*mut usize)->i32;
    fn yichen_mobile_resume_vault_check(context:*mut c_void,id:*const u8,id_size:usize)->i32;
    fn yichen_mobile_resume_vault_revoke(context:*mut c_void)->i32;
    fn yichen_mobile_resume_vault_clock(context:*mut c_void,output:*mut u64)->i32;
    fn yichen_mobile_resume_vault_info(context:*mut c_void,output:*mut u8,capacity:usize,written:*mut usize)->i32;
}

#[cfg(target_os="android")]
fn check(code:i32)->Result<()> {
    match code {0=>Ok(()),1=>Err("identity.resume.not_found".to_owned()),4=>Err("identity.resume.material_invalid".to_owned()),5=>Err("identity.resume.device_locked".to_owned()),_=>Err("identity.resume.keystore_unavailable".to_owned())}
}

impl MobileResumeVault {
    #[cfg(target_os="android")]
    pub unsafe fn from_jni(env:*mut c_void,object:*mut c_void)->Result<Self> {
        let context = unsafe { yichen_mobile_resume_vault_new(env,object) };
        if context.is_null() {return Err("identity.resume.keystore_unavailable".to_owned());}
        Ok(Self{context:context as usize})
    }

    pub fn clock(&self)->Result<[u64;3]> {
        #[cfg(target_os="android")]
        {
            let mut clock=[0_u64;3];
            check(unsafe {yichen_mobile_resume_vault_clock(self.context as *mut c_void,clock.as_mut_ptr())})?;
            return Ok(clock);
        }
        #[cfg(feature="host-resume-tests")]
        {return Ok(self.test.lock().map_err(|_|"identity.resume.keystore_unavailable")?.clock);}
        #[cfg(not(any(target_os="android",feature="host-resume-tests")))]
        Err("identity.resume.keystore_unavailable".to_owned())
    }

    pub fn remember(&self,identity:&UnlockedFormalIdentity,binding:&[u8],grant_id:&str,expiry:u64)->Result<()> {
        if binding.is_empty() || binding.len()>4096 || grant_id.len()!=32
            || !grant_id.bytes().all(|b|b.is_ascii_digit() || (b'a'..=b'f').contains(&b)) {
            return Err("identity.resume.binding_invalid".to_owned());
        }
        let random=Zeroizing::new(IdentityCrypto::new().random_identifier::<32>().map_err(|_|"identity.random_unavailable")?);
        let local_bytes=Zeroizing::new(random.iter().map(|byte|format!("{byte:02x}")).collect::<String>().into_bytes());
        let secret=SecretInput::from_bytes(local_bytes.to_vec())
            .map_err(|_|"identity.resume.material_invalid")?;
        let encrypted=FormalIdentityPackageService::new().create_local_resume_package(identity,&secret)
            .map_err(|error|format!("identity.package.{:?}",error.kind()))?;
        let mut material=Zeroizing::new(Vec::with_capacity(80+binding.len()+encrypted.len()));
        material.extend_from_slice(MAGIC);
        material.extend_from_slice(&(binding.len() as u32).to_le_bytes());
        material.extend_from_slice(&(encrypted.len() as u32).to_le_bytes());
        material.extend_from_slice(&local_bytes);
        material.extend_from_slice(binding);
        material.extend_from_slice(&encrypted);
        if material.len()>MAX_BYTES {return Err("identity.resume.material_invalid".to_owned());}
        self.seal_material(grant_id,expiry,&material)
    }

    pub fn public_context(&self)->Result<Vec<u8>> {
        let material=self.open_material()?;
        let (binding,_package)=parse(&material)?;
        Ok(binding.to_vec())
    }

    pub fn check_current(&self,grant_id:&str)->Result<()> {
        if grant_id.len()!=32 || !grant_id.bytes().all(|b|b.is_ascii_digit() || (b'a'..=b'f').contains(&b)) {
            return Err("identity.resume.binding_invalid".to_owned());
        }
        #[cfg(target_os="android")]
        {return check(unsafe {yichen_mobile_resume_vault_check(self.context as *mut c_void,grant_id.as_ptr(),grant_id.len())});}
        #[cfg(feature="host-resume-tests")]
        {
            let state=self.test.lock().map_err(|_|"identity.resume.keystore_unavailable")?;
            if state.blocked {return Err("identity.resume.keystore_unavailable".to_owned());}
            let (actual,_,_)=state.saved.as_ref().ok_or("identity.resume.not_found")?;
            if actual!=grant_id {return Err("identity.resume.material_invalid".to_owned());}
            if state.key.is_none() {return Err("identity.resume.keystore_unavailable".to_owned());}
            return Ok(());
        }
        #[cfg(not(any(target_os="android",feature="host-resume-tests")))]
        Err("identity.resume.keystore_unavailable".to_owned())
    }

    pub fn restore(&self,expected_context:&[u8],account_name:&str)->Result<UnlockedFormalIdentity> {
        let material=self.open_material()?;
        let (binding,package)=parse(&material)?;
        if binding!=expected_context {return Err("identity.resume.binding_invalid".to_owned());}
        let secret=SecretInput::from_utf8(String::from_utf8(material[16..80].to_vec()).map_err(|_|"identity.resume.material_invalid")?)
            .map_err(|_|"identity.resume.material_invalid")?;
        FormalIdentityPackageService::new().unlock_bytes(package,account_name,&secret)
            .map_err(|error|format!("identity.package.{:?}",error.kind()))
    }

    fn seal_material(&self,grant_id:&str,expiry:u64,material:&[u8])->Result<()> {
        #[cfg(target_os="android")]
        {return check(unsafe {yichen_mobile_resume_vault_seal(self.context as *mut c_void,grant_id.as_ptr(),grant_id.len(),expiry,material.as_ptr(),material.len())});}
        #[cfg(feature="host-resume-tests")]
        {
            let mut state=self.test.lock().map_err(|_|"identity.resume.keystore_unavailable")?;
            if state.device_locked {return Err("identity.resume.device_locked".to_owned());}
            if state.fail_revoke {return Err("identity.resume.revocation_failed".to_owned());}
            if state.fail_store {
                state.key=None;state.saved=None;
                return Err("identity.resume.keystore_unavailable".to_owned());
            }
            let crypto=IdentityCrypto::new();
            let salt=crypto.generate_kdf_salt().map_err(|_|"identity.resume.keystore_unavailable")?;
            let key=crypto.derive_encryption_key(&SecretInput::from_utf8("TEST ONLY protector secret".to_owned()).expect("test input"),&salt,yichen_identity::KdfParameters::default())
                .map_err(|_|"identity.resume.keystore_unavailable")?;
            let nonce=crypto.generate_nonce().map_err(|_|"identity.resume.keystore_unavailable")?;
            let plain=yichen_identity::SecretBytes::from_bytes(material.to_vec()).map_err(|_|"identity.resume.material_invalid")?;
            let ciphertext=crypto.encrypt(&key,&nonce,grant_id.as_bytes(),&plain).map_err(|_|"identity.resume.keystore_unavailable")?;
            state.blocked=false;state.key=Some(key);state.saved=Some((grant_id.to_owned(),nonce,ciphertext));
            let _=expiry;
            return Ok(());
        }
        #[cfg(not(any(target_os="android",feature="host-resume-tests")))]
        {let _=(grant_id,expiry,material);Err("identity.resume.keystore_unavailable".to_owned())}
    }

    fn open_material(&self)->Result<Zeroizing<Vec<u8>>> {
        #[cfg(target_os="android")]
        {
            let mut bytes=Zeroizing::new(vec![0_u8;MAX_BYTES]);let mut size=0;
            check(unsafe {yichen_mobile_resume_vault_open(self.context as *mut c_void,bytes.as_mut_ptr(),bytes.len(),&mut size)})?;
            if size==0 || size>MAX_BYTES {return Err("identity.resume.material_invalid".to_owned());}
            bytes.truncate(size);return Ok(bytes);
        }
        #[cfg(feature="host-resume-tests")]
        {
            let mut state=self.test.lock().map_err(|_|"identity.resume.keystore_unavailable")?;
            state.open_calls+=1;
            if state.device_locked {return Err("identity.resume.device_locked".to_owned());}
            if state.blocked {return Err("identity.resume.keystore_unavailable".to_owned());}
            let (id,nonce,cipher)=state.saved.as_ref().ok_or("identity.resume.not_found")?;
            let key=state.key.as_ref().ok_or("identity.resume.keystore_unavailable")?;
            let plain=IdentityCrypto::new().decrypt(key,nonce,id.as_bytes(),cipher).map_err(|_|"identity.resume.material_invalid")?;
            return Ok(Zeroizing::new(plain.expose().to_vec()));
        }
        #[cfg(not(any(target_os="android",feature="host-resume-tests")))]
        Err("identity.resume.keystore_unavailable".to_owned())
    }

    pub fn revoke(&self)->Result<()> {
        #[cfg(target_os="android")]
        {return check(unsafe {yichen_mobile_resume_vault_revoke(self.context as *mut c_void)});}
        #[cfg(feature="host-resume-tests")]
        {
            let mut state=self.test.lock().map_err(|_|"identity.resume.keystore_unavailable")?;
            if state.fail_revoke {state.blocked=true;return Err("identity.resume.revocation_failed".to_owned());}
            state.key=None;state.saved=None;state.blocked=false;return Ok(());
        }
        #[cfg(not(any(target_os="android",feature="host-resume-tests")))]
        Err("identity.resume.keystore_unavailable".to_owned())
    }

    pub fn protection(&self)->Value {
        #[cfg(target_os="android")]
        {
            let mut bytes=[0_u8;2048];let mut size=0;
            if check(unsafe {yichen_mobile_resume_vault_info(self.context as *mut c_void,bytes.as_mut_ptr(),bytes.len(),&mut size)}).is_ok()
                && size<=bytes.len() {if let Ok(value)=serde_json::from_slice(&bytes[..size]) {return value;}}
        }
        #[cfg(feature="host-resume-tests")]
        {return json!({"provider":"test_only_memory_protector","available":true,"security_level":0,"hardware_backed":false});}
        #[cfg(not(feature="host-resume-tests"))]
        json!({"provider":"android_keystore","available":false,"security_level":null,"hardware_backed":false})
    }
}

fn parse(material:&[u8])->Result<(&[u8],&[u8])> {
    if material.len()<81 || material.len()>MAX_BYTES || material.get(..8)!=Some(MAGIC.as_slice())
        || !material[16..80].iter().all(|byte|byte.is_ascii_digit() || (b'a'..=b'f').contains(byte)) {
        return Err("identity.resume.material_invalid".to_owned());
    }
    let binding=u32::from_le_bytes(material[8..12].try_into().expect("header")) as usize;
    let package=u32::from_le_bytes(material[12..16].try_into().expect("header")) as usize;
    if binding==0 || binding>4096 || package==0 || 80_usize.checked_add(binding).and_then(|n|n.checked_add(package))!=Some(material.len()) {
        return Err("identity.resume.material_invalid".to_owned());
    }
    Ok((&material[80..80+binding],&material[80+binding..]))
}

#[cfg(target_os="android")]
impl Drop for MobileResumeVault {
    fn drop(&mut self) {unsafe {yichen_mobile_resume_vault_drop(self.context as *mut c_void)};}
}

#[cfg(feature="host-resume-tests")]
struct TestState {
    clock:[u64;3],fail_revoke:bool,fail_store:bool,blocked:bool,device_locked:bool,open_calls:u64,key:Option<yichen_identity::EncryptionKey>,
    saved:Option<(String,yichen_identity::AeadNonce,yichen_identity::Ciphertext)>,
}
#[cfg(feature="host-resume-tests")]
impl MobileResumeVault {
    pub fn test_only(clock:[u64;3])->Self {Self{test:std::sync::Mutex::new(TestState{clock,fail_revoke:false,fail_store:false,blocked:false,device_locked:false,open_calls:0,key:None,saved:None})}}
    pub fn test_open_calls(&self)->u64 {self.test.lock().expect("test lock").open_calls}
    pub fn test_remove_key(&self) {self.test.lock().expect("test lock").key=None;}
    pub fn test_grant_id(&self,grant_id:&str) {self.test.lock().expect("test lock").saved.as_mut().expect("test saved").0=grant_id.to_owned();}
    pub fn test_device_locked(&self,value:bool) {self.test.lock().expect("test lock").device_locked=value;}
    pub fn test_clock(&self,clock:[u64;3]) {self.test.lock().expect("test lock").clock=clock;}
    pub fn test_fail_revoke(&self,value:bool) {self.test.lock().expect("test lock").fail_revoke=value;}
    pub fn test_fail_store(&self,value:bool) {self.test.lock().expect("test lock").fail_store=value;}
    pub fn test_tamper(&self) {
        let mut state=self.test.lock().expect("test lock");
        let (_,_,cipher)=state.saved.as_mut().expect("test saved");
        let mut bytes=cipher.as_bytes().to_vec();bytes[0]^=1;
        *cipher=yichen_identity::Ciphertext::from_bytes(bytes).expect("test ciphertext");
    }
    pub fn test_rewrite_context(&self,binding:&[u8]) {
        let mut state=self.test.lock().expect("test lock");
        let (id,nonce,cipher)=state.saved.as_ref().expect("test saved");
        let key=state.key.as_ref().expect("test key");
        let crypto=IdentityCrypto::new();
        let plain=crypto.decrypt(key,nonce,id.as_bytes(),cipher).expect("test material");
        let (_,package)=parse(plain.expose()).expect("test parsed material");
        let mut material=Zeroizing::new(Vec::with_capacity(80+binding.len()+package.len()));
        material.extend_from_slice(MAGIC);
        material.extend_from_slice(&(binding.len() as u32).to_le_bytes());
        material.extend_from_slice(&(package.len() as u32).to_le_bytes());
        material.extend_from_slice(&plain.expose()[16..80]);
        material.extend_from_slice(binding);
        material.extend_from_slice(package);
        let input=yichen_identity::SecretBytes::from_bytes(material.to_vec()).expect("test rewritten material");
        let nonce=crypto.generate_nonce().expect("test nonce");
        let ciphertext=crypto.encrypt(key,&nonce,id.as_bytes(),&input).expect("test encryption");
        state.saved=Some((id.clone(),nonce,ciphertext));
    }
}
