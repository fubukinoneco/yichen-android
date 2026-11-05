"""Exact Android 0.1.68 chart ability pin, retained independently of current schemas."""
import json
from importlib.resources import files

from core.beichen_hub.contracts import AbilityProtocol


_RELEASE_020 = r'''
{
  "schema_version": "1.0",
  "protocol_id": "beichen.data_chart.design",
  "protocol_name": "数据图表设计",
  "version": "0.2.0",
  "description": "数据图表设计：真实教学、对话者明确要求图示，或已有解释仍明确不理解且图能解决具体困难时使用。普通问答、简短定义、润色和无图示增益时不进入；允许退出不画图。",
  "disclosure": "core",
  "group_id": null,
  "entry_node": "disclose",
  "nodes": [
    {
      "schema_version": "1.0",
      "node_id": "disclose",
      "node_type": "tool",
      "title": "按会话阶段披露",
      "description": "",
      "interface_ref": {
        "schema_version": "1.0",
        "kind": "tool",
        "ref_id": "beichen.data_chart.design_stage",
        "display_name": null,
        "registry_hint": null
      },
      "instruction": null,
      "frontend_fields": {},
      "metadata": {
        "tool_argument_bindings": {
          "request": {
            "context_key": "request"
          }
        }
      }
    },
    {
      "schema_version": "1.0",
      "node_id": "output",
      "node_type": "output",
      "title": "返回本阶段材料",
      "description": "",
      "interface_ref": null,
      "instruction": null,
      "frontend_fields": {},
      "metadata": {}
    }
  ],
  "bindings": [
    {
      "schema_version": "1.0",
      "from_node": "disclose",
      "to_node": "output",
      "label": null,
      "condition": null,
      "is_default": false
    }
  ],
  "allowed_node_types": [
    "tool",
    "mcp",
    "skill",
    "script",
    "protocol",
    "llm_step",
    "condition",
    "frontend",
    "memory",
    "output",
    "policy"
  ],
  "when_to_use": "真实教学、明确图示需求、已有解释仍明确不理解，且图有具体增益。",
  "when_not_to_use": "普通问答、简短定义、润色或无图示增益；进入后仍可exit。",
  "output_contract": "三阶段完整导航、所选登记表、固定生成PNG引用。生成不发送；发送由独立工具明确决定。",
  "repair_notes": "执行前通过beichen_describe_capability精读本能力完整定义及beichen.data_chart.design_stage工具参数。能力披露不自动授予其依赖工具；不能绕过原D2披露。生成完成后仅需要发送时另行精读并调用beichen.data_chart.send。",
  "allow_normal_users": false,
  "frontend_fields": {},
  "metadata": {
    "publication": "android_data_chart_v1",
    "model_calls": false,
    "input_schema": {
      "type": "object",
      "properties": {
        "request": {
          "type": "object",
          "properties": {
            "session": {
              "type": "string",
              "pattern": "^[a-z][a-z0-9_-]{0,63}$",
              "maxLength": 64
            },
            "action": {
              "type": "string",
              "enum": [
                "navigate",
                "select",
                "submit",
                "exit"
              ]
            },
            "trigger": {
              "type": "string",
              "enum": [
                "teaching",
                "explicit_visual_request",
                "persistent_confusion"
              ]
            },
            "need": {
              "type": "string",
              "minLength": 1,
              "maxLength": 8000
            },
            "trigger_evidence": {
              "type": "string",
              "minLength": 1,
              "maxLength": 8000
            },
            "expected_gain": {
              "type": "string",
              "minLength": 1,
              "maxLength": 8000
            },
            "confusion_evidence": {
              "type": "string",
              "minLength": 1,
              "maxLength": 8000
            },
            "single_insufficient": {
              "type": "string",
              "minLength": 1,
              "maxLength": 8000
            },
            "reason": {
              "type": "string",
              "minLength": 1,
              "maxLength": 8000
            },
            "prior_explanation_refs": {
              "type": "array",
              "minItems": 1,
              "maxItems": 32,
              "items": {
                "type": "string",
                "minLength": 1,
                "maxLength": 8000
              }
            },
            "selection": {
              "type": "array",
              "minItems": 1,
              "maxItems": 4,
              "items": {
                "type": "object",
                "properties": {
                  "id": {
                    "type": "string",
                    "pattern": "^[a-z][a-z0-9_-]{0,63}$",
                    "maxLength": 64
                  },
                  "branch": {
                    "type": "string",
                    "maxLength": 128
                  },
                  "object": {
                    "type": "string",
                    "minLength": 1,
                    "maxLength": 8000
                  },
                  "angle": {
                    "type": "string",
                    "minLength": 1,
                    "maxLength": 8000
                  },
                  "purpose": {
                    "type": "string",
                    "minLength": 1,
                    "maxLength": 8000
                  }
                },
                "required": [
                  "id",
                  "branch"
                ],
                "additionalProperties": false
              }
            },
            "pairwise": {
              "type": "array",
              "maxItems": 6,
              "items": {
                "type": "object",
                "properties": {
                  "ids": {
                    "type": "array",
                    "minItems": 2,
                    "maxItems": 2,
                    "uniqueItems": true,
                    "items": {
                      "type": "string",
                      "pattern": "^[a-z][a-z0-9_-]{0,63}$",
                      "maxLength": 64
                    }
                  },
                  "distinction": {
                    "type": "string",
                    "minLength": 1,
                    "maxLength": 8000
                  }
                },
                "required": [
                  "ids",
                  "distinction"
                ],
                "additionalProperties": false
              }
            },
            "registrations": {
              "type": "array",
              "minItems": 1,
              "maxItems": 4,
              "items": {
                "type": "object"
              }
            }
          },
          "required": [
            "action",
            "session"
          ],
          "additionalProperties": false
        }
      },
      "required": [
        "request"
      ],
      "additionalProperties": false
    },
    "generation_sends": false,
    "maintenance_owner": "android_data_chart"
  },
  "tags": [
    "android",
    "education",
    "visual-explanation"
  ]
}
'''


def historical_data_chart_protocols():
    current_before_presentations = json.loads(files("mobile_data_chart_assets").joinpath("history-0.2.1.json").read_text(encoding="utf-8"))
    return (AbilityProtocol.model_validate(json.loads(_RELEASE_020)),
        AbilityProtocol.model_validate(current_before_presentations),
        AbilityProtocol.model_validate_json(files("mobile_data_chart_assets").joinpath("history-0.2.2.json").read_text(encoding="utf-8")))

