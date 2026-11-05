use std::collections::BTreeSet;

use serde::{Deserialize, Serialize};

use crate::validation::{validate_identifier, validate_namespace};
use crate::{ContractValidationError, RevisionedWritePrecondition, validate_optional_browser_url};

pub const DESKTOP_LAYOUT_CONTRACT_VERSION: u16 = 2;
pub const DESKTOP_LAYOUT_MAX_DESKTOPS: usize = 5;
pub const DESKTOP_LAYOUT_MAX_WINDOWS: usize = 128;
pub const DESKTOP_LAYOUT_MIN_UI_SCALE: f64 = 0.75;
pub const DESKTOP_LAYOUT_MAX_UI_SCALE: f64 = 1.5;

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[cfg_attr(feature = "typescript", derive(ts_rs::TS))]
#[cfg_attr(feature = "typescript", ts(export))]
#[serde(rename_all = "snake_case")]
pub enum DesktopLayoutWindowKind {
    WorkspaceSummary,
    ComponentView,
    Browser,
    AiConversation,
    ServerForum,
    FixedModule,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[cfg_attr(feature = "typescript", derive(ts_rs::TS))]
#[cfg_attr(feature = "typescript", ts(export))]
#[serde(rename_all = "snake_case")]
pub enum DesktopLayoutWindowPresentation {
    Desktop,
    Minimized,
    Closed,
}

#[derive(Debug, Clone, Copy, Default, PartialEq, Eq, Serialize, Deserialize)]
#[cfg_attr(feature = "typescript", derive(ts_rs::TS))]
#[cfg_attr(feature = "typescript", ts(export))]
#[serde(rename_all = "snake_case")]
pub enum DesktopLayoutStrategy {
    #[default]
    Overlap,
    Magnetic,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[cfg_attr(feature = "typescript", derive(ts_rs::TS))]
#[cfg_attr(feature = "typescript", ts(export))]
#[cfg_attr(not(feature = "typescript"), serde(deny_unknown_fields))]
pub struct DesktopLayoutRect {
    pub x: i32,
    pub y: i32,
    pub width: u32,
    pub height: u32,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[cfg_attr(feature = "typescript", derive(ts_rs::TS))]
#[cfg_attr(feature = "typescript", ts(export))]
#[cfg_attr(not(feature = "typescript"), serde(deny_unknown_fields))]
pub struct DesktopLayoutWindow {
    pub window_id: String,
    pub kind: DesktopLayoutWindowKind,
    pub target_id: String,
    pub component_id: Option<String>,
    pub view_id: Option<String>,
    pub style_profile_ref: Option<String>,
    pub browser_url: Option<String>,
    #[serde(default)]
    pub browser_label: Option<String>,
    pub rect: DesktopLayoutRect,
    pub z_order: u16,
    pub maximized: bool,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub presentation: Option<DesktopLayoutWindowPresentation>,
    /// Legacy v2 compatibility mirror. New writers also persist `presentation`.
    #[serde(default)]
    pub hidden: bool,
    #[serde(default = "default_window_locked")]
    pub locked: bool,
}

const fn default_window_locked() -> bool {
    true
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[cfg_attr(feature = "typescript", derive(ts_rs::TS))]
#[cfg_attr(feature = "typescript", ts(export))]
#[cfg_attr(not(feature = "typescript"), serde(deny_unknown_fields))]
pub struct DesktopLayoutDesktop {
    pub desktop_id: String,
    pub name: String,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    #[cfg_attr(feature = "typescript", ts(optional))]
    pub layout_strategy: Option<DesktopLayoutStrategy>,
    pub windows: Vec<DesktopLayoutWindow>,
    pub active_window_id: Option<String>,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[cfg_attr(feature = "typescript", derive(ts_rs::TS))]
#[cfg_attr(feature = "typescript", ts(export))]
#[cfg_attr(not(feature = "typescript"), serde(deny_unknown_fields))]
pub struct DesktopLayoutHostWindow {
    pub width: u32,
    pub height: u32,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[cfg_attr(feature = "typescript", derive(ts_rs::TS))]
#[cfg_attr(feature = "typescript", ts(export))]
#[cfg_attr(not(feature = "typescript"), serde(deny_unknown_fields))]
pub struct DesktopLayoutSnapshot {
    pub contract_version: u16,
    pub desktop_id: String,
    #[cfg_attr(feature = "typescript", ts(type = "number"))]
    pub revision: u64,
    #[cfg_attr(feature = "typescript", ts(type = "number | null"))]
    pub saved_at_unix_ms: Option<u64>,
    pub active_desktop_id: String,
    pub desktops: Vec<DesktopLayoutDesktop>,
    pub host_window: DesktopLayoutHostWindow,
    pub ui_scale: f64,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[cfg_attr(feature = "typescript", derive(ts_rs::TS))]
#[cfg_attr(feature = "typescript", ts(export))]
#[cfg_attr(not(feature = "typescript"), serde(deny_unknown_fields))]
pub struct DesktopLayoutLoadRequest {
    pub desktop_id: String,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[cfg_attr(feature = "typescript", derive(ts_rs::TS))]
#[cfg_attr(feature = "typescript", ts(export))]
#[cfg_attr(not(feature = "typescript"), serde(deny_unknown_fields))]
pub struct DesktopLayoutSaveRequest {
    pub precondition: RevisionedWritePrecondition,
    pub snapshot: DesktopLayoutSnapshot,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[cfg_attr(feature = "typescript", derive(ts_rs::TS))]
#[cfg_attr(feature = "typescript", ts(export))]
#[serde(rename_all = "snake_case")]
pub enum DesktopLayoutInstanceKind {
    Browser,
    ComponentView,
    ServerForum,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[cfg_attr(feature = "typescript", derive(ts_rs::TS))]
#[cfg_attr(feature = "typescript", ts(export))]
#[cfg_attr(not(feature = "typescript"), serde(deny_unknown_fields))]
pub struct DesktopLayoutInstanceProjectionRemoveRequest {
    pub desktop_id: String,
    pub instance_kind: DesktopLayoutInstanceKind,
    pub target_id: String,
}

impl DesktopLayoutLoadRequest {
    pub fn validate(&self) -> Result<(), ContractValidationError> {
        validate_namespace("desktop_id", &self.desktop_id)
    }
}

impl DesktopLayoutSaveRequest {
    pub fn validate(&self) -> Result<(), ContractValidationError> {
        self.precondition.validate()?;
        self.snapshot.validate()?;
        if self.precondition.target_type != "desktop.layout"
            || self.precondition.target_id != self.snapshot.desktop_id
            || self.precondition.expected_revision != self.snapshot.revision
        {
            return Err(ContractValidationError::new(
                "precondition",
                "must bind the layout draft revision",
            ));
        }
        Ok(())
    }
}

impl DesktopLayoutInstanceProjectionRemoveRequest {
    pub fn validate(&self) -> Result<(), ContractValidationError> {
        validate_namespace("desktop_id", &self.desktop_id)?;
        validate_identifier("target_id", &self.target_id)
    }
}

impl DesktopLayoutSnapshot {
    pub fn empty(desktop_id: String) -> Result<Self, ContractValidationError> {
        let snapshot = Self {
            contract_version: DESKTOP_LAYOUT_CONTRACT_VERSION,
            desktop_id,
            revision: 0,
            saved_at_unix_ms: None,
            active_desktop_id: "desktop.main".to_owned(),
            desktops: vec![DesktopLayoutDesktop {
                desktop_id: "desktop.main".to_owned(),
                name: "Desktop 1".to_owned(),
                layout_strategy: Some(DesktopLayoutStrategy::Overlap),
                windows: Vec::new(),
                active_window_id: None,
            }],
            host_window: DesktopLayoutHostWindow {
                width: 1280,
                height: 800,
            },
            ui_scale: 1.0,
        };
        snapshot.validate()?;
        Ok(snapshot)
    }

    pub fn validate(&self) -> Result<(), ContractValidationError> {
        if self.contract_version != DESKTOP_LAYOUT_CONTRACT_VERSION {
            return Err(ContractValidationError::new(
                "contract_version",
                "is unsupported",
            ));
        }
        validate_namespace("desktop_id", &self.desktop_id)?;
        if self.desktops.is_empty() || self.desktops.len() > DESKTOP_LAYOUT_MAX_DESKTOPS {
            return Err(ContractValidationError::new(
                "desktops",
                "must contain between one and five desktops",
            ));
        }
        let mut desktop_ids = BTreeSet::new();
        for desktop in &self.desktops {
            desktop.validate()?;
            if !desktop_ids.insert(desktop.desktop_id.as_str()) {
                return Err(ContractValidationError::new(
                    "desktops",
                    "must contain unique desktop IDs",
                ));
            }
        }
        if !desktop_ids.contains(self.active_desktop_id.as_str()) {
            return Err(ContractValidationError::new(
                "active_desktop_id",
                "must reference a saved desktop",
            ));
        }
        self.host_window.validate()?;
        if !self.ui_scale.is_finite()
            || !(DESKTOP_LAYOUT_MIN_UI_SCALE..=DESKTOP_LAYOUT_MAX_UI_SCALE).contains(&self.ui_scale)
        {
            return Err(ContractValidationError::new(
                "ui_scale",
                "must be between 0.75 and 1.5",
            ));
        }
        if self.revision == 0 && self.saved_at_unix_ms.is_some() {
            return Err(ContractValidationError::new(
                "saved_at_unix_ms",
                "cannot exist before the first save",
            ));
        }
        Ok(())
    }
}

impl DesktopLayoutDesktop {
    fn validate(&self) -> Result<(), ContractValidationError> {
        validate_namespace("desktop_id", &self.desktop_id)?;
        validate_desktop_name(&self.name)?;
        if self.windows.len() > DESKTOP_LAYOUT_MAX_WINDOWS {
            return Err(ContractValidationError::new(
                "windows",
                "exceeds the per-desktop window limit",
            ));
        }
        let mut ids = BTreeSet::new();
        let mut z_orders = BTreeSet::new();
        let mut component_targets = BTreeSet::new();
        let mut browser_targets = BTreeSet::new();
        let mut forum_targets = BTreeSet::new();
        let mut fixed_module_targets = BTreeSet::new();
        let mut ai_conversation_target = None;
        for window in &self.windows {
            window.validate()?;
            if !ids.insert(window.window_id.as_str()) || !z_orders.insert(window.z_order) {
                return Err(ContractValidationError::new(
                    "windows",
                    "must contain unique window IDs and z-order values",
                ));
            }
            let target_is_unique = match window.kind {
                DesktopLayoutWindowKind::ComponentView => {
                    component_targets.insert(window.target_id.as_str())
                }
                DesktopLayoutWindowKind::Browser => {
                    browser_targets.insert(window.target_id.as_str())
                }
                DesktopLayoutWindowKind::AiConversation => ai_conversation_target
                    .replace(window.target_id.as_str())
                    .is_none(),
                DesktopLayoutWindowKind::ServerForum => {
                    forum_targets.insert(window.target_id.as_str())
                }
                DesktopLayoutWindowKind::FixedModule => {
                    fixed_module_targets.insert(window.target_id.as_str())
                }
                DesktopLayoutWindowKind::WorkspaceSummary => true,
            };
            if !target_is_unique {
                return Err(ContractValidationError::new(
                    "windows",
                    "must not repeat a component, browser, forum, fixed module, or AI target within one desktop",
                ));
            }
        }
        if let Some(active) = self.active_window_id.as_ref() {
            let active_window = self
                .windows
                .iter()
                .find(|window| window.window_id == *active)
                .ok_or_else(|| {
                    ContractValidationError::new(
                        "active_window_id",
                        "must reference a saved window in the same desktop",
                    )
                })?;
            if active_window.resolved_presentation() != DesktopLayoutWindowPresentation::Desktop {
                return Err(ContractValidationError::new(
                    "active_window_id",
                    "must reference a desktop-presented window",
                ));
            }
        }
        Ok(())
    }
}

impl DesktopLayoutHostWindow {
    fn validate(&self) -> Result<(), ContractValidationError> {
        if self.width < 960 || self.height < 640 || self.width > 16_384 || self.height > 16_384 {
            return Err(ContractValidationError::new(
                "host_window",
                "must be between 960x640 and 16384x16384",
            ));
        }
        Ok(())
    }
}

fn validate_desktop_name(value: &str) -> Result<(), ContractValidationError> {
    if value.trim() != value
        || value.is_empty()
        || value.chars().count() > 64
        || value.chars().any(char::is_control)
    {
        return Err(ContractValidationError::new(
            "name",
            "must be a trimmed display name of at most 64 characters",
        ));
    }
    Ok(())
}

impl DesktopLayoutWindow {
    #[must_use]
    pub fn resolved_presentation(&self) -> DesktopLayoutWindowPresentation {
        self.presentation.unwrap_or(if self.hidden {
            DesktopLayoutWindowPresentation::Closed
        } else {
            DesktopLayoutWindowPresentation::Desktop
        })
    }

    fn validate(&self) -> Result<(), ContractValidationError> {
        validate_identifier("window_id", &self.window_id)?;
        validate_identifier("target_id", &self.target_id)?;
        if self.z_order == 0
            || self.rect.width < 240
            || self.rect.height < 160
            || self.rect.width > 16_384
            || self.rect.height > 16_384
        {
            return Err(ContractValidationError::new(
                "window",
                "contains invalid Windows desktop geometry or z-order",
            ));
        }
        match self.kind {
            DesktopLayoutWindowKind::WorkspaceSummary
                if self.component_id.is_none()
                    && self.view_id.is_none()
                    && self.style_profile_ref.is_none()
                    && self.browser_url.is_none()
                    && self.browser_label.is_none() =>
            {
                Ok(())
            }
            DesktopLayoutWindowKind::ComponentView => {
                if self.browser_url.is_some() {
                    return Err(ContractValidationError::new(
                        "browser_url",
                        "must be empty for component windows",
                    ));
                }
                if self.browser_label.is_some() {
                    return Err(ContractValidationError::new(
                        "browser_label",
                        "must be empty for component windows",
                    ));
                }
                validate_namespace(
                    "component_id",
                    self.component_id.as_deref().ok_or_else(|| {
                        ContractValidationError::new("component_id", "is required")
                    })?,
                )?;
                validate_namespace(
                    "view_id",
                    self.view_id
                        .as_deref()
                        .ok_or_else(|| ContractValidationError::new("view_id", "is required"))?,
                )?;
                validate_namespace(
                    "style_profile_ref",
                    self.style_profile_ref.as_deref().ok_or_else(|| {
                        ContractValidationError::new("style_profile_ref", "is required")
                    })?,
                )
            }
            DesktopLayoutWindowKind::Browser
                if self.component_id.is_none()
                    && self.view_id.is_none()
                    && self.style_profile_ref.is_none() =>
            {
                validate_optional_browser_url("browser_url", self.browser_url.as_deref())?;
                validate_optional_window_label(self.browser_label.as_deref())
            }
            DesktopLayoutWindowKind::AiConversation
                if self.target_id == "system.ai-conversation"
                    && self.component_id.is_none()
                    && self.view_id.is_none()
                    && self.style_profile_ref.is_none()
                    && self.browser_url.is_none()
                    && self.browser_label.is_none() =>
            {
                Ok(())
            }
            DesktopLayoutWindowKind::ServerForum
                if self.component_id.is_none()
                    && self.view_id.is_none()
                    && self.style_profile_ref.is_none()
                    && self.browser_url.is_none()
                    && self.browser_label.is_none() =>
            {
                Ok(())
            }
            DesktopLayoutWindowKind::FixedModule
                if self.component_id.is_none()
                    && self.view_id.is_none()
                    && self.style_profile_ref.is_none()
                    && self.browser_url.is_none()
                    && self.browser_label.is_none() =>
            {
                validate_namespace("target_id", &self.target_id)
            }
            _ => Err(ContractValidationError::new(
                "window",
                "contains fields that do not match its kind",
            )),
        }
    }
}

fn validate_optional_window_label(value: Option<&str>) -> Result<(), ContractValidationError> {
    let Some(value) = value else {
        return Ok(());
    };
    if value.trim() != value
        || value.is_empty()
        || value.chars().count() > 96
        || value.chars().any(char::is_control)
    {
        return Err(ContractValidationError::new(
            "browser_label",
            "must be a trimmed label of at most 96 characters",
        ));
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn layout_snapshot_stores_shared_references_without_business_content() {
        let window = component_window("window-01", "instance-01", false);
        let mut snapshot = snapshot_with_desktop(window.clone());
        snapshot.desktops.push(DesktopLayoutDesktop {
            desktop_id: "desktop.secondary".to_owned(),
            name: "Desktop 2".to_owned(),
            layout_strategy: Some(DesktopLayoutStrategy::Magnetic),
            windows: vec![DesktopLayoutWindow {
                window_id: "window-02".to_owned(),
                ..window
            }],
            active_window_id: Some("window-02".to_owned()),
        });
        assert!(snapshot.validate().is_ok());
        let value = serde_json::to_value(snapshot).expect("serialize");
        assert!(value.get("body").is_none());
        assert!(value.get("render_target").is_none());
        assert!(value.get("windows").is_none());
    }

    #[test]
    fn browser_layout_stores_only_last_url_and_window_geometry() {
        let snapshot = snapshot_with_desktop(DesktopLayoutWindow {
            window_id: "browser-window-01".to_owned(),
            kind: DesktopLayoutWindowKind::Browser,
            target_id: "browser-layout-01".to_owned(),
            component_id: None,
            view_id: None,
            style_profile_ref: None,
            browser_url: Some("https://example.com".to_owned()),
            browser_label: Some("示例".to_owned()),
            rect: DesktopLayoutRect {
                x: 20,
                y: 20,
                width: 800,
                height: 560,
            },
            z_order: 1,
            maximized: false,
            presentation: None,
            hidden: false,
            locked: true,
        });
        snapshot.validate().expect("valid browser snapshot");
        let value = serde_json::to_value(snapshot).expect("serialize");
        assert!(value.get("history").is_none());
        assert!(value.get("cookie").is_none());
        assert!(value.get("download").is_none());
    }

    #[test]
    fn repeated_component_target_is_rejected_only_within_one_desktop() {
        let mut snapshot =
            snapshot_with_desktop(component_window("window-01", "instance-01", false));
        snapshot.desktops[0]
            .windows
            .push(component_window("window-02", "instance-01", false));
        snapshot.desktops[0].windows[1].z_order = 2;
        assert_eq!(
            snapshot.validate().expect_err("duplicate target").field(),
            "windows"
        );
    }

    #[test]
    fn distinct_component_instances_can_share_one_desktop() {
        let mut snapshot =
            snapshot_with_desktop(component_window("window-01", "instance-01", false));
        let mut second = component_window("window-02", "instance-02", false);
        second.z_order = 2;
        snapshot.desktops[0].windows.push(second);

        snapshot
            .validate()
            .expect("distinct component instances are valid on one desktop");
    }

    #[test]
    fn active_window_cannot_reference_hidden_window() {
        let snapshot = snapshot_with_desktop(component_window("window-01", "instance-01", true));
        assert_eq!(
            snapshot.validate().expect_err("hidden active").field(),
            "active_window_id"
        );
    }

    #[test]
    fn ai_conversation_is_a_single_system_window_per_desktop() {
        let mut snapshot = snapshot_with_desktop(ai_conversation_window("ai-window-01"));
        assert!(snapshot.validate().is_ok());

        let mut duplicate = ai_conversation_window("ai-window-02");
        duplicate.z_order = 2;
        snapshot.desktops[0].windows.push(duplicate);
        assert_eq!(
            snapshot
                .validate()
                .expect_err("duplicate AI window")
                .field(),
            "windows"
        );

        snapshot.desktops[0].windows.truncate(1);
        snapshot.desktops[0].windows[0].target_id = "system.other".to_owned();
        assert_eq!(
            snapshot.validate().expect_err("wrong AI target").field(),
            "window"
        );
    }

    #[test]
    fn forum_window_is_workspace_scoped_and_unique_per_desktop() {
        let forum = DesktopLayoutWindow {
            window_id: "forum-window-01".to_owned(),
            kind: DesktopLayoutWindowKind::ServerForum,
            target_id: "1".repeat(32),
            component_id: None,
            view_id: None,
            style_profile_ref: None,
            browser_url: None,
            browser_label: None,
            rect: DesktopLayoutRect {
                x: 20,
                y: 20,
                width: 760,
                height: 560,
            },
            z_order: 1,
            maximized: false,
            presentation: None,
            hidden: false,
            locked: true,
        };
        let mut snapshot = snapshot_with_desktop(forum.clone());
        snapshot.validate().expect("valid forum window");

        let mut duplicate = forum;
        duplicate.window_id = "forum-window-02".to_owned();
        duplicate.z_order = 2;
        snapshot.desktops[0].windows.push(duplicate);
        assert_eq!(
            snapshot
                .validate()
                .expect_err("duplicate workspace forum")
                .field(),
            "windows"
        );
    }

    #[test]
    fn fixed_module_window_uses_a_unique_module_namespace() {
        let fixed_module = DesktopLayoutWindow {
            window_id: "fixed-module-window-01".to_owned(),
            kind: DesktopLayoutWindowKind::FixedModule,
            target_id: "system.pixel_room".to_owned(),
            component_id: None,
            view_id: None,
            style_profile_ref: None,
            browser_url: None,
            browser_label: None,
            rect: DesktopLayoutRect {
                x: 20,
                y: 20,
                width: 640,
                height: 440,
            },
            z_order: 1,
            maximized: false,
            presentation: None,
            hidden: false,
            locked: true,
        };
        let mut snapshot = snapshot_with_desktop(fixed_module.clone());
        snapshot.validate().expect("valid fixed module window");

        let mut duplicate = fixed_module.clone();
        duplicate.window_id = "fixed-module-window-02".to_owned();
        duplicate.z_order = 2;
        snapshot.desktops[0].windows.push(duplicate);
        assert_eq!(
            snapshot
                .validate()
                .expect_err("duplicate fixed module")
                .field(),
            "windows"
        );

        snapshot.desktops[0].windows.truncate(1);
        snapshot.desktops[0].windows[0].target_id = "pixel-room".to_owned();
        assert_eq!(
            snapshot
                .validate()
                .expect_err("fixed module target without namespace")
                .field(),
            "target_id"
        );

        snapshot.desktops[0].windows[0] = fixed_module;
        snapshot.desktops[0].windows[0].browser_url = Some("https://example.com".to_owned());
        assert_eq!(
            snapshot
                .validate()
                .expect_err("fixed module cannot carry browser state")
                .field(),
            "window"
        );
    }

    #[test]
    fn older_v2_window_records_default_to_locked_without_a_browser_label() {
        let value = serde_json::json!({
            "window_id": "window-legacy",
            "kind": "workspace_summary",
            "target_id": "workspace-01",
            "component_id": null,
            "view_id": null,
            "style_profile_ref": null,
            "browser_url": null,
            "rect": { "x": 0, "y": 0, "width": 640, "height": 480 },
            "z_order": 1,
            "maximized": false,
            "hidden": false
        });
        let window: DesktopLayoutWindow = serde_json::from_value(value).expect("older v2 record");
        assert!(window.locked);
        assert!(window.browser_label.is_none());
        assert_eq!(
            window.resolved_presentation(),
            DesktopLayoutWindowPresentation::Desktop
        );
    }

    #[test]
    fn older_v2_desktop_records_default_to_overlap_strategy() {
        let value = serde_json::json!({
            "desktop_id": "desktop.main",
            "name": "Desktop 1",
            "windows": [],
            "active_window_id": null
        });
        let desktop: DesktopLayoutDesktop =
            serde_json::from_value(value).expect("older v2 desktop");
        assert_eq!(desktop.layout_strategy, None);
    }

    #[test]
    fn legacy_hidden_migrates_to_closed_and_explicit_presentation_wins() {
        let mut legacy = component_window("window-legacy", "instance-legacy", true);
        assert_eq!(
            legacy.resolved_presentation(),
            DesktopLayoutWindowPresentation::Closed
        );

        legacy.presentation = Some(DesktopLayoutWindowPresentation::Minimized);
        assert_eq!(
            legacy.resolved_presentation(),
            DesktopLayoutWindowPresentation::Minimized
        );
        assert_eq!(
            serde_json::to_value(&legacy).expect("serialize")["presentation"],
            "minimized"
        );

        let snapshot = snapshot_with_desktop(legacy);
        assert_eq!(
            snapshot
                .validate()
                .expect_err("minimized active window")
                .field(),
            "active_window_id"
        );
    }

    #[test]
    fn instance_projection_removal_request_is_bounded_and_kind_explicit() {
        let request = DesktopLayoutInstanceProjectionRemoveRequest {
            desktop_id: "desktop.personal".to_owned(),
            instance_kind: DesktopLayoutInstanceKind::Browser,
            target_id: "browser-0000000000000001".to_owned(),
        };
        assert!(request.validate().is_ok());
        assert_eq!(
            serde_json::to_value(&request).expect("serialize")["instance_kind"],
            "browser"
        );
    }

    fn snapshot_with_desktop(window: DesktopLayoutWindow) -> DesktopLayoutSnapshot {
        let active_window_id = Some(window.window_id.clone());
        DesktopLayoutSnapshot {
            contract_version: DESKTOP_LAYOUT_CONTRACT_VERSION,
            desktop_id: "desktop.personal".to_owned(),
            revision: 1,
            saved_at_unix_ms: Some(1),
            active_desktop_id: "desktop.main".to_owned(),
            desktops: vec![DesktopLayoutDesktop {
                desktop_id: "desktop.main".to_owned(),
                name: "Desktop 1".to_owned(),
                layout_strategy: Some(DesktopLayoutStrategy::Overlap),
                windows: vec![window],
                active_window_id,
            }],
            host_window: DesktopLayoutHostWindow {
                width: 1280,
                height: 800,
            },
            ui_scale: 1.0,
        }
    }

    fn component_window(window_id: &str, target_id: &str, hidden: bool) -> DesktopLayoutWindow {
        DesktopLayoutWindow {
            window_id: window_id.to_owned(),
            kind: DesktopLayoutWindowKind::ComponentView,
            target_id: target_id.to_owned(),
            component_id: Some("yichen.journal".to_owned()),
            view_id: Some("yichen.journal.view.document.window".to_owned()),
            style_profile_ref: Some("style.component_default".to_owned()),
            browser_url: None,
            browser_label: None,
            rect: DesktopLayoutRect {
                x: 10,
                y: 10,
                width: 640,
                height: 480,
            },
            z_order: 1,
            maximized: false,
            presentation: None,
            hidden,
            locked: true,
        }
    }

    fn ai_conversation_window(window_id: &str) -> DesktopLayoutWindow {
        DesktopLayoutWindow {
            window_id: window_id.to_owned(),
            kind: DesktopLayoutWindowKind::AiConversation,
            target_id: "system.ai-conversation".to_owned(),
            component_id: None,
            view_id: None,
            style_profile_ref: None,
            browser_url: None,
            browser_label: None,
            rect: DesktopLayoutRect {
                x: 40,
                y: 40,
                width: 720,
                height: 560,
            },
            z_order: 1,
            maximized: false,
            presentation: None,
            hidden: false,
            locked: true,
        }
    }
}
