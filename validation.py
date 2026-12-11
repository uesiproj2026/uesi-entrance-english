"""Fixed-schema validator; Python standard library only. Not a general JSON Schema engine."""
import argparse
import json
import re
import sys
from functools import lru_cache
from pathlib import Path
BASE = Path(__file__).resolve().parent
WORD_PATTERN = r"[A-Za-z]+(?:['’\-][A-Za-z]+)*|[0-9]+(?:[.,][0-9]+)*"

def pairs(items):
    obj = {}
    for key, value in items:
        if key in obj:
            raise ValueError('duplicate key: ' + key)
        obj[key] = value
    return obj

def decode_json(value):
    def invalid(value):
        raise ValueError('invalid JSON constant: ' + value)
    return json.loads(value, object_pairs_hook=pairs, parse_constant=invalid)

def read_json(path):
    return decode_json(Path(path).read_text(encoding='utf-8-sig'))

def count_words(passage):
    return len(re.findall(WORD_PATTERN, passage))

def split_paragraphs(passage):
    return re.split(r'\n\s*\n', passage.strip()) if passage.strip() else []

@lru_cache(maxsize=1)
def grammar_tags():
    rgl_text = (BASE / 'schema/tag_system.txt').read_text(encoding='utf-8')
    rg_text = (BASE / 'schema/tag_system_rg.txt').read_text(encoding='utf-8')
    rgl = re.findall(r'^\[(RGL\d+-\d+)\]', rgl_text, re.M)
    rg = re.findall(r'^\s*(RG\d+-\d+[a-z]+):[^\S\n]*(\S[^\n]*)$', rg_text, re.M)
    tags = {code: code for code in rgl}
    for code, label in rg:
        tags[code] = code
        tags[f'{code}: {label.strip()}'] = code
    return tags

def schema_errors(value, spec, path='$'):
    errors = []
    checks = {'object': lambda v: isinstance(v, dict), 'array': lambda v: isinstance(v, list),
              'string': lambda v: isinstance(v, str), 'integer': lambda v: type(v) is int}
    kind = spec.get('type')
    if kind not in checks:
        return [path + ': unsupported schema type ' + str(kind)]
    if not checks[kind](value):
        return [path + ': expected ' + kind]
    if 'enum' in spec and value not in spec['enum']:
        errors.append(path + ': invalid enum')
    if kind == 'object':
        props = spec.get('properties', {})
        errors.extend(path + ': missing ' + k for k in spec.get('required', []) if k not in value)
        if spec.get('additionalProperties') is False:
            errors.extend(path + ': extra ' + k for k in value if k not in props)
        for k in value:
            if k in props:
                errors.extend(schema_errors(value[k], props[k], path + '.' + k))
    elif kind == 'array':
        for i, item in enumerate(value):
            errors.extend(schema_errors(item, spec['items'], f'{path}[{i}]'))
    return errors

def validate(data, source=None):
    spec = read_json(BASE/'schema/schema.json')['json_schema']['schema']
    errors = schema_errors(data, spec)
    if errors:
        return errors
    passage = data['text']['passage']
    if not passage.strip(): errors.append('text.passage: empty')
    if not data['text']['jp_translation'].strip(): errors.append('text.jp_translation: empty')
    if source is not None and passage != source: errors.append('text.passage: source mismatch')
    if data['meta']['year'] and not re.fullmatch(r'[0-9]{4}', data['meta']['year']): errors.append('meta.year: expected four digits or empty')
    if data['meta']['word_count'] != str(count_words(passage)): errors.append('meta.word_count: count mismatch')
    roles = data['structure']['paragraph_roles']
    ids = [p['p'] for p in roles]
    if not roles or ids != list(range(1, len(roles)+1)): errors.append('paragraph_roles: expected consecutive IDs starting at 1')
    paragraphs = split_paragraphs(passage)
    if len(paragraphs) != len(roles): errors.append('paragraph_roles: count differs from blank-line paragraphs; check extraction boundaries')
    for rel in data['structure']['logic_relations']:
        if rel['from_p'] not in {str(i) for i in ids} or rel['to_p'] not in {str(i) for i in ids}: errors.append('logic_relations: missing paragraph reference')
        if rel['from_p'] == rel['to_p']: errors.append('logic_relations: self reference')
    tags = grammar_tags()
    level = data['meta']['level_tag']
    spans = set()
    for i, item in enumerate(data['grammar_analysis']):
        span = item['span_en']
        if not span or span not in passage: errors.append(f'grammar_analysis[{i}]: quote not in passage')
        if span in spans: errors.append(f'grammar_analysis[{i}]: duplicate quote')
        spans.add(span)
        if any(tag not in tags for tag in item['tag_ver2']): errors.append(f'grammar_analysis[{i}]: unknown/noncanonical tag')
        codes = [tags.get(tag, tag) for tag in item['tag_ver2']]
        if len(codes) != len(set(codes)): errors.append(f'grammar_analysis[{i}]: duplicate tag')
        if item['difficulty'] != level: errors.append(f'grammar_analysis[{i}]: level mismatch')
    seen = set()
    tokens = {w.casefold() for w in re.findall(WORD_PATTERN, passage)}
    for i, item in enumerate(data['vocab_analysis']['keywords']):
        word = item['word'].casefold()
        if word not in tokens: errors.append(f'keywords[{i}]: word form not in passage')
        if word in seen: errors.append(f'keywords[{i}]: duplicate word')
        seen.add(word)
        if item['level'] != level: errors.append(f'keywords[{i}]: level mismatch')
    for i, item in enumerate(data['vocab_analysis']['collocations']):
        if item['expr'] not in passage or len(re.findall(WORD_PATTERN,item['expr'])) < 2: errors.append(f'collocations[{i}]: expected phrase from passage')
    return errors

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('json_file')
    parser.add_argument('--source')
    args = parser.parse_args()
    try:
        source = None
        if args.source:
            with open(args.source, encoding='utf-8', newline='') as f: source = f.read()
        errors = validate(read_json(args.json_file), source)
    except (OSError, ValueError, KeyError) as exc:
        print('INPUT ERROR:', exc, file=sys.stderr)
        return 2
    for error in errors: print('ERROR:', error, file=sys.stderr)
    if not errors: print('PASS: structural and consistency checks only; review translation and grammar separately.')
    return 1 if errors else 0

if __name__ == '__main__': sys.exit(main())
