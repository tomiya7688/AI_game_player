"""Provider API v1のschemaの写し（Issue #239）。

正本はschemas/inference_provider/v1。一致はtests/test_provider_v1_http.pyで固定する。
注記の$schema・$id・titleは除く。
"""

from __future__ import annotations

SCHEMAS: dict[str, dict] = {
    "cancel_request": {
        "type": "object",
        "additionalProperties": False,
        "required": ["schema", "target_request_id", "trace_id"],
        "properties": {
            "schema": {"const": "kadoka.inference.cancel-request/1"},
            "target_request_id": {"type": "string", "minLength": 1, "maxLength": 128},
            "trace_id": {"type": "string", "minLength": 1, "maxLength": 128},
        },
    },
    "cancel_response": {
        "type": "object",
        "additionalProperties": False,
        "required": ["schema", "target_request_id", "status"],
        "properties": {
            "schema": {"const": "kadoka.inference.cancel-response/1"},
            "target_request_id": {"type": "string", "minLength": 1, "maxLength": 128},
            "status": {
                "enum": ["accepted", "not_found", "already_finished", "unsupported"]
            },
            "message": {"type": ["string", "null"], "maxLength": 2048},
        },
    },
    "capabilities_response": {
        "type": "object",
        "additionalProperties": False,
        "required": [
            "schema",
            "provider_id",
            "provider_version",
            "protocol_version",
            "operations",
            "input_modalities",
            "response_formats",
            "streaming",
            "cancellation",
        ],
        "properties": {
            "schema": {"const": "kadoka.inference.capabilities/1"},
            "provider_id": {"type": "string", "minLength": 1, "maxLength": 64},
            "provider_version": {"type": "string", "minLength": 1, "maxLength": 64},
            "protocol_version": {"const": 1},
            "operations": {
                "type": "array",
                "minItems": 1,
                "uniqueItems": True,
                "items": {
                    "enum": ["decision", "outcome_assessment", "text_generation"]
                },
            },
            "input_modalities": {
                "type": "array",
                "minItems": 1,
                "uniqueItems": True,
                "items": {"enum": ["text", "json", "image"]},
            },
            "response_formats": {
                "type": "array",
                "minItems": 1,
                "uniqueItems": True,
                "items": {
                    "enum": [
                        "candidate_selection",
                        "text",
                        "json_object",
                        "json_schema",
                    ]
                },
            },
            "streaming": {"const": False},
            "cancellation": {"type": "boolean"},
            "max_concurrency": {"type": ["integer", "null"], "minimum": 1},
            "max_context_tokens": {"type": ["integer", "null"], "minimum": 1},
            "max_output_tokens": {"type": ["integer", "null"], "minimum": 1},
            "extensions": {"type": "object", "additionalProperties": True},
        },
    },
    "health_response": {
        "type": "object",
        "additionalProperties": False,
        "required": [
            "schema",
            "provider_id",
            "provider_version",
            "status",
            "protocol_versions",
        ],
        "properties": {
            "schema": {"const": "kadoka.inference.health/1"},
            "provider_id": {"type": "string", "minLength": 1, "maxLength": 64},
            "provider_version": {"type": "string", "minLength": 1, "maxLength": 64},
            "status": {"enum": ["healthy", "degraded", "unavailable"]},
            "protocol_versions": {
                "type": "array",
                "minItems": 1,
                "uniqueItems": True,
                "items": {"type": "integer", "minimum": 1},
            },
            "uptime_ms": {"type": ["integer", "null"], "minimum": 0},
            "active_requests": {"type": ["integer", "null"], "minimum": 0},
            "message": {"type": ["string", "null"], "maxLength": 2048},
            "extensions": {"type": "object", "additionalProperties": True},
        },
    },
    "inference_request": {
        "type": "object",
        "additionalProperties": False,
        "required": [
            "schema",
            "request_id",
            "operation",
            "model",
            "context",
            "input",
            "constraints",
            "sampling",
            "privacy",
        ],
        "properties": {
            "schema": {"const": "kadoka.inference.request/1"},
            "request_id": {"type": "string", "minLength": 1, "maxLength": 128},
            "operation": {
                "enum": ["decision", "outcome_assessment", "text_generation"]
            },
            "model": {
                "type": "object",
                "additionalProperties": False,
                "required": ["id"],
                "properties": {
                    "id": {"type": "string", "minLength": 1, "maxLength": 256},
                    "revision": {"type": ["string", "null"], "maxLength": 256},
                },
            },
            "context": {
                "type": "object",
                "additionalProperties": False,
                "required": ["trace_id"],
                "properties": {
                    "trace_id": {"type": "string", "minLength": 1, "maxLength": 128},
                    "session_id": {"type": ["string", "null"], "maxLength": 128},
                    "turn_id": {"type": ["string", "integer", "null"]},
                    "frame_id": {"type": ["string", "integer", "null"]},
                    "created_at": {"type": ["string", "null"], "format": "date-time"},
                },
            },
            "input": {
                "type": "object",
                "additionalProperties": False,
                "properties": {
                    "messages": {
                        "type": "array",
                        "minItems": 1,
                        "items": {"$ref": "#/$defs/message"},
                    },
                    "decision_context": {
                        "type": "object",
                        "additionalProperties": True,
                    },
                    "allowed_action_ids": {
                        "type": "array",
                        "minItems": 1,
                        "uniqueItems": True,
                        "items": {"type": "string", "minLength": 1, "maxLength": 256},
                    },
                    "outcome_context": {"type": "object", "additionalProperties": True},
                },
            },
            "constraints": {
                "type": "object",
                "additionalProperties": False,
                "required": ["deadline_ms", "max_output_tokens", "response_format"],
                "properties": {
                    "deadline_ms": {"type": "integer", "minimum": 1, "maximum": 600000},
                    "max_output_tokens": {
                        "type": "integer",
                        "minimum": 1,
                        "maximum": 65536,
                    },
                    "response_format": {"$ref": "#/$defs/responseFormat"},
                    "stop": {
                        "type": "array",
                        "maxItems": 32,
                        "items": {"type": "string", "maxLength": 256},
                    },
                },
            },
            "sampling": {
                "type": "object",
                "additionalProperties": False,
                "properties": {
                    "temperature": {"type": "number", "minimum": 0, "maximum": 2},
                    "top_p": {"type": "number", "exclusiveMinimum": 0, "maximum": 1},
                    "top_k": {"type": ["integer", "null"], "minimum": 1},
                    "seed": {"type": ["integer", "null"]},
                },
            },
            "privacy": {
                "type": "object",
                "additionalProperties": False,
                "required": [
                    "remote_transmission_allowed",
                    "data_classes",
                    "sensitive_data_present",
                ],
                "properties": {
                    "remote_transmission_allowed": {"type": "boolean"},
                    "data_classes": {
                        "type": "array",
                        "uniqueItems": True,
                        "items": {
                            "enum": [
                                "decision_context",
                                "ocr_text",
                                "cropped_image",
                                "raw_frame",
                                "history",
                                "trace",
                                "ui_metadata",
                                "model_output",
                            ]
                        },
                    },
                    "sensitive_data_present": {"type": "boolean"},
                    "policy_ref": {"type": ["string", "null"], "maxLength": 256},
                },
            },
            "extensions": {"type": "object", "additionalProperties": True},
        },
        "allOf": [
            {
                "if": {
                    "properties": {"operation": {"const": "decision"}},
                    "required": ["operation"],
                },
                "then": {
                    "properties": {
                        "input": {
                            "required": ["decision_context", "allowed_action_ids"]
                        },
                        "constraints": {
                            "properties": {
                                "response_format": {
                                    "properties": {
                                        "type": {"const": "candidate_selection"}
                                    },
                                    "required": ["type"],
                                }
                            }
                        },
                    }
                },
            },
            {
                "if": {
                    "properties": {"operation": {"const": "outcome_assessment"}},
                    "required": ["operation"],
                },
                "then": {"properties": {"input": {"required": ["outcome_context"]}}},
            },
            {
                "if": {
                    "properties": {"operation": {"const": "text_generation"}},
                    "required": ["operation"],
                },
                "then": {"properties": {"input": {"required": ["messages"]}}},
            },
        ],
        "$defs": {
            "message": {
                "type": "object",
                "additionalProperties": False,
                "required": ["role", "content"],
                "properties": {
                    "role": {"enum": ["system", "developer", "user", "assistant"]},
                    "content": {
                        "type": "array",
                        "minItems": 1,
                        "items": {
                            "oneOf": [
                                {
                                    "type": "object",
                                    "additionalProperties": False,
                                    "required": ["type", "text"],
                                    "properties": {
                                        "type": {"const": "text"},
                                        "text": {"type": "string"},
                                    },
                                },
                                {
                                    "type": "object",
                                    "additionalProperties": False,
                                    "required": ["type", "value"],
                                    "properties": {
                                        "type": {"const": "json"},
                                        "value": {},
                                    },
                                },
                                {
                                    "type": "object",
                                    "additionalProperties": False,
                                    "required": ["type", "mime_type", "sha256"],
                                    "properties": {
                                        "type": {"const": "image"},
                                        "mime_type": {
                                            "enum": [
                                                "image/png",
                                                "image/jpeg",
                                                "image/webp",
                                            ]
                                        },
                                        "sha256": {
                                            "type": "string",
                                            "pattern": "^[a-fA-F0-9]{64}$",
                                        },
                                        "artifact_ref": {
                                            "type": "string",
                                            "minLength": 1,
                                            "maxLength": 1024,
                                        },
                                        "data_base64": {
                                            "type": "string",
                                            "minLength": 1,
                                            "contentEncoding": "base64",
                                        },
                                    },
                                    "oneOf": [
                                        {
                                            "required": ["artifact_ref"],
                                            "not": {"required": ["data_base64"]},
                                        },
                                        {
                                            "required": ["data_base64"],
                                            "not": {"required": ["artifact_ref"]},
                                        },
                                    ],
                                },
                            ]
                        },
                    },
                },
            },
            "responseFormat": {
                "type": "object",
                "additionalProperties": False,
                "required": ["type"],
                "properties": {
                    "type": {
                        "enum": [
                            "candidate_selection",
                            "text",
                            "json_object",
                            "json_schema",
                        ]
                    },
                    "json_schema": {
                        "type": ["object", "null"],
                        "additionalProperties": True,
                    },
                },
                "allOf": [
                    {
                        "if": {
                            "properties": {"type": {"const": "json_schema"}},
                            "required": ["type"],
                        },
                        "then": {
                            "required": ["json_schema"],
                            "properties": {"json_schema": {"type": "object"}},
                        },
                    }
                ],
            },
        },
    },
    "inference_response": {
        "type": "object",
        "additionalProperties": False,
        "required": ["schema", "request_id", "status", "operation", "timing"],
        "properties": {
            "schema": {"const": "kadoka.inference.response/1"},
            "request_id": {"type": "string", "minLength": 1, "maxLength": 128},
            "status": {"enum": ["success", "error", "cancelled", "timeout"]},
            "operation": {
                "enum": ["decision", "outcome_assessment", "text_generation"]
            },
            "provider": {
                "type": ["object", "null"],
                "additionalProperties": False,
                "required": [
                    "provider_id",
                    "provider_version",
                    "protocol_version",
                    "model_id",
                ],
                "properties": {
                    "provider_id": {"type": "string", "minLength": 1, "maxLength": 64},
                    "provider_version": {
                        "type": "string",
                        "minLength": 1,
                        "maxLength": 64,
                    },
                    "protocol_version": {"const": 1},
                    "model_id": {"type": "string", "minLength": 1, "maxLength": 256},
                    "model_revision": {"type": ["string", "null"], "maxLength": 256},
                },
            },
            "result": {"type": ["object", "null"], "additionalProperties": True},
            "error": {
                "type": ["object", "null"],
                "additionalProperties": False,
                "required": ["code", "message", "retryable"],
                "properties": {
                    "code": {
                        "enum": [
                            "invalid_request",
                            "unsupported_protocol",
                            "unsupported_operation",
                            "model_unavailable",
                            "schema_violation",
                            "deadline_exceeded",
                            "rate_limited",
                            "auth_failed",
                            "provider_unavailable",
                            "provider_error",
                            "cancelled",
                        ]
                    },
                    "message": {"type": "string", "minLength": 1, "maxLength": 4096},
                    "retryable": {"type": "boolean"},
                    "details": {
                        "type": ["object", "null"],
                        "additionalProperties": True,
                    },
                },
            },
            "usage": {
                "type": ["object", "null"],
                "additionalProperties": False,
                "properties": {
                    "input_tokens": {"type": ["integer", "null"], "minimum": 0},
                    "output_tokens": {"type": ["integer", "null"], "minimum": 0},
                    "total_tokens": {"type": ["integer", "null"], "minimum": 0},
                },
            },
            "timing": {
                "type": "object",
                "additionalProperties": False,
                "required": ["total_ms"],
                "properties": {
                    "queue_ms": {"type": ["number", "null"], "minimum": 0},
                    "inference_ms": {"type": ["number", "null"], "minimum": 0},
                    "total_ms": {"type": "number", "minimum": 0},
                },
            },
            "extensions": {"type": "object", "additionalProperties": True},
        },
        "allOf": [
            {
                "if": {
                    "properties": {"status": {"const": "success"}},
                    "required": ["status"],
                },
                "then": {
                    "required": ["provider", "result"],
                    "properties": {
                        "error": {"type": "null"},
                        "provider": {"type": "object"},
                    },
                },
            },
            {
                "if": {
                    "properties": {
                        "status": {"enum": ["error", "cancelled", "timeout"]}
                    },
                    "required": ["status"],
                },
                "then": {
                    "required": ["error"],
                    "properties": {
                        "result": {"type": "null"},
                        "error": {"type": "object"},
                    },
                },
            },
            {
                "if": {
                    "properties": {
                        "status": {"const": "success"},
                        "operation": {"const": "decision"},
                    },
                    "required": ["status", "operation"],
                },
                "then": {
                    "properties": {
                        "result": {
                            "type": "object",
                            "additionalProperties": False,
                            "required": ["selected_action_id"],
                            "properties": {
                                "selected_action_id": {
                                    "type": "string",
                                    "minLength": 1,
                                    "maxLength": 256,
                                },
                                "confidence": {
                                    "type": ["number", "null"],
                                    "minimum": 0,
                                    "maximum": 1,
                                },
                                "reason": {
                                    "type": ["string", "null"],
                                    "maxLength": 8192,
                                },
                            },
                        }
                    }
                },
            },
            {
                "if": {
                    "properties": {
                        "status": {"const": "success"},
                        "operation": {"const": "outcome_assessment"},
                    },
                    "required": ["status", "operation"],
                },
                "then": {
                    "properties": {
                        "result": {
                            "type": "object",
                            "additionalProperties": False,
                            "required": ["outcome", "confidence"],
                            "properties": {
                                "outcome": {
                                    "enum": ["success", "failure", "ongoing", "unknown"]
                                },
                                "confidence": {
                                    "type": "number",
                                    "minimum": 0,
                                    "maximum": 1,
                                },
                                "evidence": {
                                    "type": "array",
                                    "items": {"type": "string", "maxLength": 2048},
                                },
                            },
                        }
                    }
                },
            },
            {
                "if": {
                    "properties": {
                        "status": {"const": "success"},
                        "operation": {"const": "text_generation"},
                    },
                    "required": ["status", "operation"],
                },
                "then": {
                    "properties": {
                        "result": {
                            "type": "object",
                            "additionalProperties": False,
                            "required": ["text"],
                            "properties": {"text": {"type": "string"}, "json": {}},
                        }
                    }
                },
            },
        ],
    },
    "models_response": {
        "type": "object",
        "additionalProperties": False,
        "required": ["schema", "provider_id", "provider_version", "models"],
        "properties": {
            "schema": {"const": "kadoka.inference.models/1"},
            "provider_id": {"type": "string", "minLength": 1, "maxLength": 64},
            "provider_version": {"type": "string", "minLength": 1, "maxLength": 64},
            "models": {
                "type": "array",
                "items": {
                    "type": "object",
                    "additionalProperties": False,
                    "required": [
                        "id",
                        "display_name",
                        "operations",
                        "input_modalities",
                        "loaded",
                        "is_default",
                    ],
                    "properties": {
                        "id": {"type": "string", "minLength": 1, "maxLength": 256},
                        "revision": {"type": ["string", "null"], "maxLength": 256},
                        "display_name": {
                            "type": "string",
                            "minLength": 1,
                            "maxLength": 256,
                        },
                        "operations": {
                            "type": "array",
                            "minItems": 1,
                            "uniqueItems": True,
                            "items": {
                                "enum": [
                                    "decision",
                                    "outcome_assessment",
                                    "text_generation",
                                ]
                            },
                        },
                        "input_modalities": {
                            "type": "array",
                            "minItems": 1,
                            "uniqueItems": True,
                            "items": {"enum": ["text", "json", "image"]},
                        },
                        "context_window_tokens": {
                            "type": ["integer", "null"],
                            "minimum": 1,
                        },
                        "max_output_tokens": {
                            "type": ["integer", "null"],
                            "minimum": 1,
                        },
                        "loaded": {"type": "boolean"},
                        "is_default": {"type": "boolean"},
                        "local_artifact": {"type": ["boolean", "null"]},
                        "metadata": {"type": "object", "additionalProperties": True},
                    },
                },
            },
        },
    },
}
