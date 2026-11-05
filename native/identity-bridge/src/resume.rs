//! Nonsecret, Android-local remember-login deadline policy. No recovery key API lives here.
use serde::{Deserialize, Serialize};
use serde_json::{Value, json};

pub type Result<T> = std::result::Result<T, String>;
pub const DAY_MS: u64 = 86_400_000;
pub const PASSWORD_WINDOW_MS: u64 = 300_000;
const CLOCK_TOLERANCE_MS: u64 = 120_000;

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct ClockStamp { pub boot: u64, pub wall: u64, pub elapsed: u64 }

#[derive(Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Binding {
    pub version: u32,
    pub grant_id: String,
    pub policy: String,
    pub formal_person_id: String,
    pub account_name: String,
    pub display_name: String,
    pub identity_public_key_hex: String,
    pub device_id: String,
    pub native_principal_id: String,
    pub hardware_fingerprint: String,
    pub workspace_database_key: String,
    pub identity_directory: String,
    pub package_sha256: String,
    pub duration_days: u32,
    pub boot_count: u64,
    pub issued_at_unix_ms: u64,
    pub expires_at_unix_ms: u64,
    pub issued_at_elapsed_ms: u64,
    pub expires_at_elapsed_ms: u64,
}

pub fn validate_password_window(verified: ClockStamp, now: ClockStamp) -> Result<()> {
    if verified.boot != now.boot || now.elapsed < verified.elapsed || now.wall < verified.wall {
        return Err("identity.resume.clock_invalid".to_owned());
    }
    let wall_delta = now.wall - verified.wall;
    let elapsed_delta = now.elapsed - verified.elapsed;
    if wall_delta.abs_diff(elapsed_delta) > CLOCK_TOLERANCE_MS {
        return Err("identity.resume.clock_invalid".to_owned());
    }
    if elapsed_delta >= PASSWORD_WINDOW_MS { return Err("identity.resume.password_required".to_owned()); }
    Ok(())
}

impl Binding {
    pub fn validate_time(&self, clock: ClockStamp) -> Result<()> {
        if self.version != 1 || self.policy != "app_private_keystore"
            || self.issued_at_unix_ms == 0 || !matches!(self.duration_days, 3 | 7 | 30)
            || self.grant_id.len() != 32 || !self.grant_id.bytes().all(|b| b.is_ascii_digit() || (b'a'..=b'f').contains(&b))
            || self.issued_at_unix_ms.checked_add(u64::from(self.duration_days) * DAY_MS) != Some(self.expires_at_unix_ms)
            || self.issued_at_elapsed_ms.checked_add(u64::from(self.duration_days) * DAY_MS) != Some(self.expires_at_elapsed_ms) {
            return Err("identity.resume.binding_invalid".to_owned());
        }
        if clock.boot != self.boot_count || clock.elapsed < self.issued_at_elapsed_ms
            || clock.wall < self.issued_at_unix_ms {
            return Err("identity.resume.clock_invalid".to_owned());
        }
        if clock.elapsed >= self.expires_at_elapsed_ms || clock.wall >= self.expires_at_unix_ms {
            return Err("identity.resume.expired".to_owned());
        }
        let wall_delta = clock.wall - self.issued_at_unix_ms;
        let elapsed_delta = clock.elapsed - self.issued_at_elapsed_ms;
        if wall_delta.abs_diff(elapsed_delta) > CLOCK_TOLERANCE_MS {
            return Err("identity.resume.clock_invalid".to_owned());
        }
        Ok(())
    }

    pub fn state(&self, state: &str, protection: Value) -> Value {
        json!({"enabled":true,"state":state,"policy":"app_private_keystore",
            "duration_days":self.duration_days,"issued_at_unix_ms":self.issued_at_unix_ms,
            "expires_at_unix_ms":self.expires_at_unix_ms,
            "issued_at_elapsed_ms":self.issued_at_elapsed_ms,"expires_at_elapsed_ms":self.expires_at_elapsed_ms,
            "reason_code":null,"protection":protection})
    }
}

pub fn state(state: &str, code: Option<&str>, protection: Value) -> Value {
    json!({"enabled":false,"state":state,"policy":"app_private_keystore","duration_days":null,
        "issued_at_unix_ms":null,"expires_at_unix_ms":null,"issued_at_elapsed_ms":null,
        "expires_at_elapsed_ms":null,"reason_code":code,"protection":protection})
}

#[cfg(test)]
mod tests {
    use super::*;
    fn fixture(days: u32) -> Binding {
        Binding {version:1,grant_id:"a".repeat(32),policy:"app_private_keystore".to_owned(),
            formal_person_id:"formal".to_owned(),account_name:"account".to_owned(),display_name:"name".to_owned(),
            identity_public_key_hex:"b".repeat(64),device_id:"device".to_owned(),native_principal_id:"c".repeat(64),
            hardware_fingerprint:"d".repeat(64),workspace_database_key:"workspace".to_owned(),
            identity_directory:"local".to_owned(),package_sha256:"e".repeat(64),duration_days:days,boot_count:3,
            issued_at_unix_ms:1_800_000_000_000,expires_at_unix_ms:1_800_000_000_000 + u64::from(days)*DAY_MS,
            issued_at_elapsed_ms:12_000,expires_at_elapsed_ms:12_000 + u64::from(days)*DAY_MS}
    }
    fn at(binding: &Binding, delta: u64) -> ClockStamp {
        ClockStamp {boot:binding.boot_count,wall:binding.issued_at_unix_ms+delta,elapsed:binding.issued_at_elapsed_ms+delta}
    }
    #[test]
    fn fixed_3_7_30_day_deadlines_are_exclusive_and_do_not_slide() {
        for days in [3,7,30] {
            let grant = fixture(days);
            let expiry = u64::from(days)*DAY_MS;
            assert!(grant.validate_time(at(&grant,0)).is_ok());
            assert!(grant.validate_time(at(&grant,expiry-1)).is_ok());
            assert_eq!(grant.validate_time(at(&grant,expiry)).unwrap_err(), "identity.resume.expired");
            assert_eq!(grant.expires_at_unix_ms,grant.issued_at_unix_ms+expiry);
        }
    }
    #[test]
    fn whole_phone_reboot_or_elapsed_rollback_require_password() {
        let grant = fixture(3);
        let mut clock = at(&grant,1000);
        clock.boot += 1;
        assert_eq!(grant.validate_time(clock).unwrap_err(),"identity.resume.clock_invalid");
        clock.boot = grant.boot_count;
        clock.elapsed = grant.issued_at_elapsed_ms-1;
        assert_eq!(grant.validate_time(clock).unwrap_err(),"identity.resume.clock_invalid");
    }
    #[test]
    fn wall_clock_rollback_or_large_forward_jump_cannot_extend_grant() {
        let grant = fixture(7);
        let mut clock = at(&grant,1000);
        clock.wall = grant.issued_at_unix_ms-1;
        assert_eq!(grant.validate_time(clock).unwrap_err(),"identity.resume.clock_invalid");
        clock.wall = grant.issued_at_unix_ms+1000+CLOCK_TOLERANCE_MS+1;
        assert_eq!(grant.validate_time(clock).unwrap_err(),"identity.resume.clock_invalid");
    }
    #[test]
    fn invalid_durations_tampered_deadlines_and_overflow_are_rejected() {
        for days in [0,1,4,29,31,u32::MAX] {
            let grant = fixture(days);
            assert_eq!(grant.validate_time(at(&grant,0)).unwrap_err(),"identity.resume.binding_invalid");
        }
        let mut grant = fixture(30);
        grant.expires_at_elapsed_ms += 1;
        assert_eq!(grant.validate_time(at(&grant,0)).unwrap_err(),"identity.resume.binding_invalid");
        grant.issued_at_unix_ms = u64::MAX;
        assert_eq!(grant.validate_time(ClockStamp{boot:3,wall:u64::MAX,elapsed:12_000}).unwrap_err(),"identity.resume.binding_invalid");
    }
    #[test]
    fn password_freshness_is_5_minutes_and_same_boot_only() {
        let start = ClockStamp{boot:3,wall:1_800_000_000_000,elapsed:12_000};
        assert!(validate_password_window(start,ClockStamp{boot:3,wall:start.wall+299_999,elapsed:start.elapsed+299_999}).is_ok());
        assert_eq!(validate_password_window(start,ClockStamp{boot:3,wall:start.wall+300_000,elapsed:start.elapsed+300_000}).unwrap_err(),"identity.resume.password_required");
        assert_eq!(validate_password_window(start,ClockStamp{boot:4,..start}).unwrap_err(),"identity.resume.clock_invalid");
    }
    #[test]
    fn incompatible_policy_and_version_are_not_silently_accepted() {
        let mut grant = fixture(3);
        grant.policy = "plaintext_password".to_owned();
        assert!(grant.validate_time(at(&grant,0)).is_err());
        grant.policy = "app_private_keystore".to_owned();
        grant.version = 2;
        assert!(grant.validate_time(at(&grant,0)).is_err());
    }
    #[test]
    fn public_state_is_nonsecret_and_reports_fixed_policy() {
        let grant = fixture(3);
        let report = grant.state("available",json!({"security_level":0,"hardware_backed":false}));
        assert_eq!(report["policy"],"app_private_keystore");
        assert_eq!(report["expires_at_unix_ms"],grant.expires_at_unix_ms);
        assert_eq!(report["issued_at_elapsed_ms"],grant.issued_at_elapsed_ms);
        assert_eq!(report["expires_at_elapsed_ms"],grant.expires_at_elapsed_ms);
        assert_eq!(report["expires_at_elapsed_ms"].as_u64().expect("expiry")
            -report["issued_at_elapsed_ms"].as_u64().expect("issuance"),3*DAY_MS);
        assert!(report.get("grant_id").is_none());
        assert!(report.get("identity_public_key_hex").is_none());
        for name in ["disabled","revoked","expired","clock_invalid","unavailable","revocation_failed"] {
            let inactive=state(name,None,json!({"available":false}));
            assert_eq!(inactive["enabled"],false);
            for field in ["issued_at_unix_ms","expires_at_unix_ms","issued_at_elapsed_ms","expires_at_elapsed_ms"] {
                assert!(inactive.get(field).expect("explicit metadata field").is_null());
            }
        }
    }
}
