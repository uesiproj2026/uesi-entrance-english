"""Validate UESI grading.json (1.0.0 and 1.1.0) and optional companion JSON files."""
import argparse
from decimal import Decimal
from functools import lru_cache
import re
import sys
from pathlib import Path
from jsonschema import Draft202012Validator

from validation import read_json

HERE = Path(__file__).resolve().parent

def validate_target(target):
    """Check v1.1 provenance cross-references and design weights (percent)."""
    errors = []
    names = set(target['target_universities'])
    profiles = target['university_profiles']
    ids = [p['profile_id'] for p in profiles]
    profile_names = [p['university'] for p in profiles]
    if len(set(ids)) != len(ids):
        errors.append('target: duplicate profile_id')
    if set(profile_names) != names or len(profile_names) != len(names):
        errors.append('target: exactly one profile per target university required')
    weights = {k: Decimal(str(v)) for k, v in target['fusion_weights'].items()}
    if set(weights) != names:
        errors.append('target: fusion_weights university mismatch')
    if sum(weights.values()) != Decimal('100'):
        errors.append('target: fusion_weights must total 100 percent')
    if any(w != w.quantize(Decimal('0.01')) for w in weights.values()):
        errors.append('target: fusion_weights allow at most two decimal places')
    if (weights and target['weight_policy'] == 'equal'
            and max(weights.values()) - min(weights.values()) > Decimal('0.01')):
        errors.append('target: equal weights must differ by at most 0.01 percentage points')
    active_sets = []
    for dim, spec in target['dimension_sources'].items():
        refs = set(spec['profile_ids'])
        if not refs.issubset(set(ids)):
            errors.append(f'target: unknown profile reference in {dim}')
        if refs:
            active_sets.append(frozenset(refs))
    if set().union(*active_sets) != set(ids):
        errors.append('target: every listed profile must be used by a dimension')
    mode = target['generation_mode']
    if mode == 'single_university' and target['university'] != target['target_universities'][0]:
        errors.append('target: single_university label mismatch')
    if target['course_group'] == 'HIGH_SCHOOL' and mode != 'single_university':
        errors.append('target: high school exams must not use university fusion modes')
    if mode == 'group_fusion' and not any(len(s) >= 2 for s in active_sets):
        errors.append('target: group_fusion needs a dimension using multiple profiles')
    if mode == 'hybrid' and len(set(active_sets)) < 2:
        errors.append('target: hybrid needs distinct source sets across dimensions')
    return errors

@lru_cache(maxsize=1)
def grading_schema():
    schema = read_json(HERE / 'schema/grading.schema.json')
    Draft202012Validator.check_schema(schema)
    return Draft202012Validator(schema)


def validate(data, rg_text=None):
    errors = [f'{e.json_path}: {e.message}' for e in grading_schema().iter_errors(data)]
    if errors:
        return errors
    if rg_text is None:
        rg_text = (HERE / 'schema/tag_system_rg.txt').read_text(encoding='utf-8')
    if data['schema_version'] == '1.1.0':
        errors.extend(validate_target(data['target']))
    rg = set(re.findall(r'^\s*(RG\d+-\d+[a-z]+)\s*:', rg_text, re.M))
    seen = set()
    def unique(value):
        if value in seen:
            errors.append(f'duplicate ID: {value}')
        seen.add(value)
    passages = {}
    for passage in data['passages']:
        pid = passage['passage_id']; unique(pid); passages[pid] = set()
        for para in passage['paragraphs']:
            unique(para['paragraph_id'])
            for sentence in para['sentences']:
                sid = sentence['sentence_id']; unique(sid); passages[pid].add(sid)
    if sum(i['max_points'] for i in data['items']) != data['total_points']:
        errors.append('total_points mismatch')
    for i in data['items']:
        iid = i['item_id']; unique(iid)
        if i['passage_id'] is not None and i['passage_id'] not in passages:
            errors.append(f'{iid}: unknown passage_id')
        for e in i['evidence']:
            if e['passage_id'] not in passages or not set(e['sentence_ids']).issubset(passages[e['passage_id']]):
                errors.append(f'{iid}: unknown evidence reference')
        if i['skills']['primary'] in i['skills']['secondary']:
            errors.append(f'{iid}: duplicate primary skill')
        for t in i['skills']['rg_tags']:
            if t not in rg:
                errors.append(f'{iid}: unknown RG tag {t}')
        if 'choices' in i:
            ids = [c['choice_id'] for c in i['choices']]
            correct = set(i['correct_ids'])
            if len(ids) != len(set(ids)) or not correct.issubset(ids):
                errors.append(f'{iid}: invalid choice IDs')
            if i['type'] == 'ordering' and correct != set(ids):
                errors.append(f'{iid}: ordering must include all IDs')
            if 'choice_analysis' in i:
                a = i['choice_analysis']
                if len(a) != len(ids) or set(c['choice_id'] for c in a) != set(ids):
                    errors.append(f'{iid}: missing or duplicate choice analysis')
                for c in a:
                    if c['is_correct'] != (c['choice_id'] in correct):
                        errors.append(f'{iid}: inconsistent choice analysis')
                    if not c['is_correct'] and not c['error_hypotheses']:
                        errors.append(f'{iid}: missing error hypothesis')
        if i['type'] == 'written':
            cs = i['rubric']['criteria']
            if sum(c['max_points'] for c in cs) != i['max_points']:
                errors.append(f'{iid}: rubric total mismatch')
            cids = [c['criterion_id'] for c in cs]
            if len(cids) != len(set(cids)):
                errors.append(f'{iid}: duplicate rubric criterion ID')
            for c in cs:
                scores = [b['points'] for b in c['bands']]
                if len(scores) != len(set(scores)) or min(scores) != 0 or max(scores) != c['max_points']:
                    errors.append(f'{iid}: invalid rubric bands')
    return errors

def validate_companion(grading, document, filename):
    if not isinstance(document, dict):
        return [f'{filename}: JSONオブジェクトが必要です。']
    errors = []
    for key in ('schema_version', 'material_id', 'target'):
        if document.get(key) != grading[key]:
            errors.append(f'{filename}: {key} が採点JSONと一致しません。')
    if filename == 'metadata.json':
        for key in ('revision', 'review_status'):
            if (type(document.get(key)) is not type(grading[key])
                    or document[key] != grading[key]):
                errors.append(f'{filename}: {key} が採点JSONと一致しません。')
    return errors


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('grading')
    parser.add_argument('--source-profile')
    parser.add_argument('--metadata')
    args = parser.parse_args()
    try:
        grading = read_json(args.grading)
        errors = validate(grading)
        if not errors:
            for path, filename in ((args.source_profile, 'source_profile.json'),
                                   (args.metadata, 'metadata.json')):
                if path:
                    errors.extend(validate_companion(grading, read_json(path), filename))
    except (ValueError, OSError) as exc:
        print(f'INPUT ERROR: {exc}', file=sys.stderr)
        return 2
    if errors:
        print('\n'.join(errors), file=sys.stderr)
        return 1
    print('PASS: schema and cross-reference checks')
    return 0


if __name__ == '__main__':
    sys.exit(main())
