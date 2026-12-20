"""Mechanical JSON transport normalization shared by repair transport/adapter.

Only BOM/whitespace, one outer Markdown JSON fence and trailing commas outside
strings are normalized. Semantic fields and values are never rewritten.
"""
import copy
import re

from .schema import digest, parse

_FENCE_RE = re.compile(r'^```[ \t]*(?:[Jj][Ss][Oo][Nn])?[ \t]*\r?\n(.*?)\r?\n?[ \t]*```$', re.DOTALL)


def remove_trailing_commas(text):
    output = []
    in_string = False
    escaped = False
    changed = False
    index = 0
    length = len(text)
    while index < length:
        char = text[index]
        if in_string:
            output.append(char)
            if escaped:
                escaped = False
            elif char == '\\':
                escaped = True
            elif char == '"':
                in_string = False
            index += 1
            continue
        if char == '"':
            in_string = True
            output.append(char)
            index += 1
            continue
        if char == ',':
            ahead = index + 1
            while ahead < length and text[ahead] in ' \t\r\n':
                ahead += 1
            if ahead < length and text[ahead] in '}]':
                changed = True
                index += 1
                continue
        output.append(char)
        index += 1
    return ''.join(output), changed


def adapt_mechanical_json(value):
    """Return {value, report}; report.semantic_repairs is always False."""
    applied = []

    def note(step):
        if step not in applied:
            applied.append(step)

    if isinstance(value, (dict, list)):
        candidate = copy.deepcopy(value)
        raw = copy.deepcopy(value)
    elif isinstance(value, str):
        text = value
        if text.startswith('\ufeff'):
            text = text[1:]
            note('strip_bom')
        stripped = text.strip()
        if stripped != text:
            text = stripped
            note('trim_whitespace')
        match = _FENCE_RE.match(text)
        if match:
            text = match.group(1)
            note('strip_markdown_fence')
            stripped = text.strip()
            if stripped != text:
                text = stripped
                note('trim_whitespace')
        repaired, changed = remove_trailing_commas(text)
        if changed:
            text = repaired
            note('remove_trailing_commas')
        raw = value
        try:
            candidate = parse(text)
        except (ValueError, TypeError) as error:
            raise ValueError('mechanical JSON adaptation failed: ' + str(error)) from error
    else:
        raise ValueError('repair output must be a JSON object or JSON text')

    try:
        report = dict(applied=applied, semantic_repairs=False,
                      raw_digest=digest(raw), adapted_digest=digest(candidate))
    except (TypeError, ValueError) as error:
        raise ValueError('repair output is not JSON-compatible') from error
    return dict(value=candidate, report=report)
