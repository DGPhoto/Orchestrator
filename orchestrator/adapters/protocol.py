"""Provider-independent output contracts. Never turn prose into a service command.

Legacy text is accepted only from explicit declarations at the start of a line.
An explicit structured response is validated as a whole; invalid JSON must not
fall back to a convenient STATUS hidden in the report.
"""
import json
import re

STATUSES = ('DONE', 'CANDIDATE', 'STOP')
CATEGORIES = ('technical', 'functional', 'editorial')
CODE_SCHEMA = {
    'type': 'object', 'additionalProperties': False,
    'required': ['status', 'report', 'question', 'category', 'options', 'recommendation'],
    'properties': {
        'status': {'type': 'string', 'enum': list(STATUSES)},
        'report': {'type': 'string'}, 'question': {'type': 'string'},
        'category': {'type': 'string', 'enum': list(CATEGORIES)},
        'options': {'type': 'array', 'items': {'type': 'string'}},
        'recommendation': {'type': 'string'},
    },
}
REVIEW_SCHEMA = {'type': 'object', 'additionalProperties': False,
                 'required': ['sha', 'verdict', 'report'],
                 'properties': {'sha': {'type': 'string'}, 'verdict': {'type': 'string'},
                                'report': {'type': 'string'}}}


class ProtocolError(ValueError):
    """Invalid, missing or ambiguous agent protocol; not a coding failure."""


class Contradiction(ProtocolError):
    """The reply says two different things: repeating it cannot decide which one is true."""


def _same_kind(ex):
    return Contradiction if isinstance(ex, Contradiction) else ProtocolError


def schema_for(mode):
    if mode == 'recover_code':
        return {**CODE_SCHEMA, 'properties': {**CODE_SCHEMA['properties'],
                'status': {'type': 'string', 'enum': [*STATUSES, 'UNRESOLVED']}}}
    return CODE_SCHEMA if mode == 'code' else REVIEW_SCHEMA


def unique_object(pairs):
    obj = {}
    for key, value in pairs:
        if key in obj:
            raise Contradiction(f'The reply has the same JSON field twice: {key}')
        obj[key] = value
    return obj


def strict_json(text):
    return json.loads(text, object_pairs_hook=unique_object)


def protocol_object(text, required=False, field='status'):
    """Recognise a JSON object or a standalone fenced JSON response.

    Also accept prose around a single fenced object for older review adapters.
    No last-object-wins behaviour. No fallback from malformed explicit JSON.
    """
    text = text.strip().lstrip('\ufeff').strip()
    if text.startswith(('{', '[')):
        try:
            return strict_json(text)
        except (ValueError, TypeError) as ex:
            raise _same_kind(ex)(f'The JSON of the reply is not valid: {ex}') from ex
    fences = re.findall(r'(?is)```json[ \t]*\r?\n(.*?)\r?\n?[ \t]*```', text)
    if fences:
        objects = []
        for block in fences:
            try:
                value = strict_json(block)
            except ValueError as ex:
                if required or re.search(r'"' + field + r'"\s*:', block):
                    raise _same_kind(ex)(f'The JSON block of the reply is not valid: {ex}') from ex
                continue
            if required or (isinstance(value, dict) and field in value):
                objects.append(value)
        if len(objects) > 1:
            raise Contradiction('The reply has more than one JSON object, so it is not clear')
        if objects:
            return objects[0]
    if required:
        raise ProtocolError('The reply has no JSON object')
    return None


# All whitespace here is horizontal. In particular a declaration must not
# consume a preceding/following line; no unanchored keyword search in prose.
_PREFIX = r'^[ \t]*(?:[>#]+[ \t]*|[-+*][ \t]+|\d+[.)][ \t]+)*[*_` \t]*'
_LABEL = re.compile(_PREFIX + r'(?P<key>STATUS|QUESTION|DOMANDA|CATEGORY|OPTIONS|RECOMMENDATION)[*_` \t]*[:：][*_` \t]*(?P<value>.*)$', re.I)
_STATUS_TOKEN = re.compile(r'^(DONE|CANDIDATE|STOP)(?![\w])', re.I)
_INLINE_STATUS = re.compile(r'\bSTATUS[*_` \t]*[:：][*_` \t]*([A-Za-z_]+)', re.I)
_ALTERNATIVE = re.compile(r'^(?:(?:or|and|oppure|o|e|but|ma)\b|/|\|)[ \t*_`]*(?:DONE|CANDIDATE|STOP)\b', re.I)


def declaration_lines(text):
    """Skip illustrative fenced code; accept a final protocol-only text fence."""
    lines = text.splitlines()
    result = []
    i = 0
    while i < len(lines):
        opening = re.match(r'^\s*(`{3,}|~{3,})\s*([\w-]*)\s*$', lines[i])
        if not opening:
            result.append(lines[i])
            i += 1
            continue
        delimiter, language = opening.groups()
        end = i + 1
        while end < len(lines) and not re.fullmatch(r'\s*' + re.escape(delimiter[0]) + '{' + str(len(delimiter)) + r',}\s*', lines[end]):
            end += 1
        if end == len(lines):
            # Never treat an unfinished example as a final declaration.
            break
        block = lines[i + 1:end]
        if (language.lower() in ('', 'text', 'plain', 'plaintext', 'md', 'markdown')
                and all(not line.strip() or _LABEL.match(line) for line in block)
                and not any(line.strip() for line in lines[end + 1:])):
            result.extend(block)
        i = end + 1
    return result


def legacy_fields(text):
    statuses, fields = [], {}
    for line in declaration_lines(text):
        match = _LABEL.match(line)
        if not match:
            continue
        key, value = match['key'].upper(), match['value'].strip()
        if key != 'STATUS':
            value = value.strip('*_` \t')
            if key == 'DOMANDA':
                key = 'QUESTION'
            if key in fields and fields[key] != value:
                raise Contradiction(f'The field {key} contradicts itself')
            fields[key] = value
            continue
        token = _STATUS_TOKEN.match(value)
        if not token:
            raise ProtocolError('The STATUS line is malformed or unknown')
        status = token[1].upper()
        tail = value[token.end():].lstrip('*_` \t')
        following = tail.lstrip(' .,!;:—–-()[]*_`\t')
        if tail.startswith('?') or _ALTERNATIVE.match(following) or _STATUS_TOKEN.match(following):
            raise Contradiction('The STATUS declaration can be read in two ways')
        statuses.append(status)
        for other in _INLINE_STATUS.findall(tail):
            if other.upper() not in STATUSES or other.upper() != status:
                raise Contradiction('Contradictory STATUS declarations on the same line')
    if len(set(statuses)) > 1:
        raise Contradiction('Contradictory STATUS declarations')
    return (statuses[0] if statuses else None), fields


def validate_code(obj):
    if not isinstance(obj, dict) or set(obj) != set(CODE_SCHEMA['required']):
        raise ProtocolError('The development reply does not follow the schema')
    if not all(isinstance(obj[k], str) for k in ('status', 'report', 'question', 'category', 'recommendation')):
        raise ProtocolError('The text fields of the development reply are not valid')
    if obj['status'] not in STATUSES or obj['category'] not in CATEGORIES:
        raise ProtocolError('Status or category not allowed')
    if not isinstance(obj['options'], list) or not all(isinstance(v, str) for v in obj['options']):
        raise ProtocolError('Options must be a list of texts')
    if obj['status'] == 'STOP' and not obj['question'].strip():
        raise ProtocolError('STOP without a precise question')
    return obj


def normalize_code(text, structured=None, explicit=False):
    if not isinstance(text, str):
        raise ProtocolError('The development output is not text')
    obj = structured if explicit or structured is not None else protocol_object(text, field='status')
    if explicit or obj is not None:
        obj = validate_code(obj)
        # If both channels exist they may not disagree. Do not inspect JSON
        # values or quoted report contents as standalone status declarations.
        if text and not text.strip().startswith(('{', '[')):
            status, _ = legacy_fields(text)
            if status and status != obj['status']:
                raise ProtocolError('The STATUS in the text and the one in the JSON contradict each other')
        return obj
    status, fields = legacy_fields(text)
    if status is None:
        raise ProtocolError('The STATUS declaration is missing')
    category = fields.get('CATEGORY', 'technical').lower()
    if category not in CATEGORIES:
        category = 'technical'
    # Old agents may explain the blocker in prose rather than QUESTION.
    question = fields.get('QUESTION', '')
    if status == 'STOP' and not question:
        question = '\n'.join(line for line in text.splitlines() if not _LABEL.match(line)).strip()
        if not question:
            raise ProtocolError('STOP without a reason')
    return {'status': status, 'report': text, 'question': question, 'category': category,
            'options': [v.strip() for v in fields.get('OPTIONS', '').split('|') if v.strip()],
            'recommendation': fields.get('RECOMMENDATION', '')}


def normalize_review(text, structured=None, explicit=False):
    obj = structured if explicit or structured is not None else protocol_object(text, required=True, field='verdict')
    if not isinstance(obj, dict) or set(obj) != set(REVIEW_SCHEMA['required']):
        raise ProtocolError('The review reply does not follow the schema')
    if not all(isinstance(obj[k], str) and obj[k].strip() for k in REVIEW_SCHEMA['required']):
        raise ProtocolError('Fields of the review are missing or are not text')
    return obj


def check_recovered_code(original, recovered):
    """Reject contradictory original declarations and invented recovery from empty evidence.

    A fresh formatting session can restate narrative evidence, but must quote
    the original narrative when no explicit status was recoverable.
    """
    text = original.get('text') or ''
    raw = original.get('structured')
    try:
        protocol_object(text, field='status')
    except Contradiction as ex:
        raise ProtocolError('The original JSON contradicts itself: a person must clarify it') from ex
    except ProtocolError:
        pass  # not readable, but not contradictory: the repeated reply can clear it
    known = raw.get('status') if isinstance(raw, dict) else None
    if not isinstance(known, str) or known not in STATUSES:
        known = None
    try:
        declared, _ = legacy_fields(text)
    except Contradiction as ex:
        raise ProtocolError('The original reply contradicts itself: a person must clarify it') from ex
    except ProtocolError:
        declared = None
    if known and declared and known != declared:
        raise ProtocolError('The two parts of the original reply contradict each other')
    expected = known or declared
    if expected and recovered['status'] != expected:
        raise ProtocolError('The repeated reply changed the original status')
    if not expected:
        # Do not infer completion from an empty response, or silently manufacture
        # evidence. Require an original, non-protocol narrative line verbatim.
        lines = [line.strip() for line in text.splitlines()
                 if len(line.strip()) >= 12 and not _LABEL.match(line)]
        if not any(line in recovered['report'] for line in lines):
            raise ProtocolError('The repeated reply does not quote the original one')
