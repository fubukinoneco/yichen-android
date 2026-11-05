"""The host-created Android channel vault, separated from identity key material."""
from mobile_identity import AndroidKeystoreSecretStore


class AndroidChannelCredentialVault(AndroidKeystoreSecretStore):
    provider_name = "android-channel-keystore-aes-gcm-v1"
