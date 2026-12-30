"""Shared canonical serialization and authoritative envelope validation."""
import hashlib
import json
import re
from pathlib import Path

from jsonschema import Draft202012Validator

ROOT = Path(__file__).resolve().parents[2]
_SURROGATE = re.compile(r"[\ud800-\udfff]")


def canonical(value, *, escape_surrogates=True):
    text = json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    if not escape_surrogates:
        return text
    # Escape surrogate code units without changing UTF-8 bytes for existing Unicode text.
    return _SURROGATE.sub(lambda match: f"\\u{ord(match[0]):04x}", text)


def digest(value):
    return hashlib.sha256(canonical(value).encode()).hexdigest()


def parse(text):
    def pairs(items):
        result = {}
        for key, value in items:
            if key in result:
                raise ValueError("duplicate JSON key")
            result[key] = value
        return result
    result = json.loads(text, object_pairs_hook=pairs,
                        parse_constant=lambda _: (_ for _ in ()).throw(ValueError("nonfinite number")))
    canonical(result)
    return result


def schema(name):
    if name in {'teacher_tool_call_v012', 'teacher_tool_result_v012', 'primitive_suggestion_v012',
                'bir_body_v012', 'teacher_workspace_action_v012', 'teacher_exploration_v012'}:
        from ..teacher_schema import schema_for
        return schema_for(name)
    value = parse((ROOT / "schemas" / (name + ".schema.json")).read_text())
    if name in {'protocol_body_v012', 'protocol_action_v012'}:
        from ..teacher_schema import core_defs
        value.setdefault('$defs', {}).update(core_defs())
        if name == 'protocol_body_v012':
            value['properties']['params']['properties']['body'] = {'$ref': '#/$defs/body', 'minItems': 1}
        else:
            for branch in value['oneOf']:
                if branch.get('properties', {}).get('version', {}).get('const') == 'protocol-body-0.1.2':
                    branch['properties']['params']['properties']['body'] = {'$ref': '#/$defs/body', 'minItems': 1}
    return value


class SchemaError(ValueError):
    def __init__(self, name, error):
        self.details = dict(schema=name, field=error.json_path, actual=error.instance,
                            constraint=error.validator, expected=error.validator_value)
        super().__init__(f"{name}: {error.json_path}: {error.message}")


def validate(name, value):
    canonical(value)
    errors = sorted(Draft202012Validator(schema(name)).iter_errors(value), key=lambda e: str(e.path))
    if errors:
        raise SchemaError(name, errors[0])
    return value


def prompt(name):
    aliases = {"reverse_patch": "reverse_translate", "reasoning_action": "reasoning_teacher",
               "project_candidate": "discover_projects", "primitive_proposal": "primitive_ingest",
               "repair_candidate_v013": "teacher_exploration_v012"}
    return (ROOT / "prompts" / (aliases.get(name, name) + ".md")).read_text(encoding="utf-8")
