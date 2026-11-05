//! Same-identity Android recovery package. Only encrypted original-format bytes leave this module.
use super::*;

impl FormalIdentityPackageService {
    pub fn create_local_resume_package(
        &self,
        unlocked: &UnlockedFormalIdentity,
        local_secret: &SecretInput,
    ) -> Result<Vec<u8>, IdentityPackageError> {
        let identity = unlocked.identity();
        let salt = self.crypto.generate_kdf_salt()
            .map_err(|_| IdentityPackageError::new(IdentityPackageErrorKind::CryptoUnavailable))?;
        let nonce = self.crypto.generate_nonce()
            .map_err(|_| IdentityPackageError::new(IdentityPackageErrorKind::CryptoUnavailable))?;
        let header = FormalIdentityHeaderWire {
            credential_type:"formal".to_owned(), identity_version:identity.identity_version,
            account_name:identity.account_name.clone(), person_id:identity.person_id.as_str().to_owned(),
            identity_public_key:encode(identity.identity_public_key.as_bytes()),
            created_at_unix_ms:identity.created_at_unix_ms,
            signature_algorithm:SIGNATURE_ALGORITHM_ID.to_owned(), kdf_algorithm:KDF_ALGORITHM_ID.to_owned(),
            kdf_memory_kib:self.kdf_parameters.memory_kib, kdf_iterations:self.kdf_parameters.iterations,
            kdf_parallelism:self.kdf_parameters.parallelism, kdf_salt:encode(salt.as_bytes()),
            encryption_algorithm:ENCRYPTION_ALGORITHM_ID.to_owned(), nonce:encode(nonce.as_bytes()),
            aad_version:1, payload_version:PAYLOAD_VERSION, extensions:BTreeMap::new(),
        };
        let header_bytes = serde_json::to_vec(&header)
            .map_err(|_| IdentityPackageError::new(IdentityPackageErrorKind::MalformedPackage))?;
        let mut payload = PrivatePayload {payload_version:PAYLOAD_VERSION,
            root_signing_key:unlocked.signing_key.export_secret().expose().to_vec(),
            display_name:identity.display_name.clone(), extensions:BTreeMap::new()};
        let plaintext_bytes = serde_json::to_vec(&payload)
            .map_err(|_| IdentityPackageError::new(IdentityPackageErrorKind::MalformedPackage))?;
        payload.root_signing_key.zeroize();
        let plaintext = SecretBytes::from_bytes(plaintext_bytes)
            .map_err(|_| IdentityPackageError::new(IdentityPackageErrorKind::MalformedPackage))?;
        let login_secret = account_bound_secret(&identity.account_name, local_secret)?;
        let key = self.crypto.derive_encryption_key(&login_secret,&salt,self.kdf_parameters)
            .map_err(|_| IdentityPackageError::new(IdentityPackageErrorKind::CryptoUnavailable))?;
        let encrypted = self.crypto.encrypt(&key,&nonce,&associated_data(&header_bytes),&plaintext)
            .map_err(|_| IdentityPackageError::new(IdentityPackageErrorKind::CryptoUnavailable))?;
        seal_container(PACKAGE_MAGIC,CONTAINER_VERSION,&header_bytes,&encrypted).map_err(map_sealed_container_error)
    }
}
