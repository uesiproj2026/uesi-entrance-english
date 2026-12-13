"""Local file handoff between the English KB and AI-assisted workflows."""

from collections import Counter
from decimal import Decimal, InvalidOperation
from io import BytesIO
import json
import re
from statistics import median
from unicodedata import normalize
from zipfile import ZIP_DEFLATED, ZipFile

from validation import BASE, WORD_PATTERN, count_words, decode_json, grammar_tags, split_paragraphs
from validation import validate as validate_analysis

MODES = {
    "single_university": "単独型",
    "group_fusion": "大学群融合型",
    "hybrid": "大学間ハイブリッド型",
}
DIMENSIONS = {
    "vocabulary": "語彙",
    "syntax": "構文",
    "discourse": "論理構造",
    "passage_length": "語数・長さ",
    "topic_text_type": "テーマ・文体",
    "question_format": "設問形式",
    "skills": "測定技能",
}
ANALYSIS_FILES = (
    "analysis/analysis_prompt_ex.md",
    "schema/schema.json",
    "schema/tag_system.txt",
)
GENERATION_FILES = (
    "analysis/generate_prompt_ex.md",
    "schema/grading.schema.json",
    "schema/tag_system.txt",
)


def json_text(value):
    return json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n"


def model_json(raw):
    """Accept a JSON document or the single fenced block returned by the analysis skill."""
    value = raw.removeprefix("\ufeff").strip()
    fenced = re.fullmatch(r"```(?:json)?[^\S\r\n]*\r?\n(.*?)\r?\n```", value, re.I | re.S)
    return decode_json(fenced[1] if fenced else value)


def make_zip(paths, attachments):
    result = BytesIO()
    with ZipFile(result, "w", ZIP_DEFLATED) as archive:
        for path in paths:
            archive.write(BASE / path, path)
        for filename, contents in attachments.items():
            archive.writestr(filename, contents)
    return result.getvalue()


def analysis_request(passage, source_exam, year, level, tag_system):
    if tag_system != "RGL":
        raise ValueError("RGLを指定してください。")
    if not passage.strip():
        raise ValueError("確認済みの英文を入力してください。")
    if year and not re.fullmatch(r"[0-9]{4}", year):
        raise ValueError("年度は西暦4桁または空欄にしてください。")
    return {
        "meta": {"source_exam": source_exam, "year": year, "level_tag": level},
        "tag_system": tag_system,
        "passage": passage,
    }


def analysis_package(request):
    return make_zip(ANALYSIS_FILES, {"analysis_request.json": json_text(request)})


def check_analysis(data, request):
    errors = validate_analysis(data, request["passage"])
    if errors:
        return errors
    for key, value in request["meta"].items():
        if data["meta"][key] != value:
            errors.append(f"meta.{key}: 依頼時の値と一致しません。")
    return errors


def read_corpora(files):
    """Read all nonblank records and retain locations for exclusions and provenance."""
    records, reports, errors = [], [], []
    for filename, payload in files:
        try:
            lines = payload.decode("utf-8-sig").split("\n")
        except UnicodeError:
            errors.append(f"{filename}: UTF-8で保存してください。")
            continue
        if lines[-1] == "":
            lines.pop()
        report = {"file": filename, "lines": len(lines), "valid_records": 0, "blank_lines": []}
        reports.append(report)
        for number, line in enumerate(lines, 1):
            if not line.strip():
                report["blank_lines"].append(number)
                continue
            try:
                value = decode_json(line)
                source = value["meta"]["source_exam"]
                passage = value["text"]["passage"]
                if not isinstance(source, str) or not source.strip():
                    raise ValueError("meta.source_exam が空か文字列以外です。")
                if not isinstance(passage, str) or not passage.strip():
                    raise ValueError("text.passage が空か文字列以外です。")
            except (KeyError, TypeError, ValueError, RecursionError) as exc:
                errors.append(f"{filename}:{number}: {exc}")
                continue
            report["valid_records"] += 1
            location = {"file": filename, "line": number, "source_exam": source}
            records.append((value, location))
    if errors:
        shown = errors[:20]
        if len(errors) > len(shown):
            shown.append(f"ほか {len(errors) - len(shown)} 件")
        raise ValueError("\n".join(shown))
    return records, reports


def search_terms(query):
    words = normalize("NFKC", query).casefold().split()
    return list(dict.fromkeys(word for word in words if word != "and"))


def searchable_values(value):
    if isinstance(value, dict):
        for child in value.values():
            yield from searchable_values(child)
    elif isinstance(value, list):
        for child in value:
            yield from searchable_values(child)
    elif isinstance(value, (str, int)):
        yield normalize("NFKC", str(value)).casefold()


def search_records(records, terms, levels):
    matches = []
    for record, location in records:
        level = record["meta"].get("level_tag")
        if levels and level not in levels:
            continue
        if terms:
            fields = "\n".join(searchable_values(record))
            if not all(term in fields for term in terms):
                continue
        matches.append((record, location))
    return matches


def suggested_target(source):
    # Keep ambiguous labels intact so the user can group them explicitly.
    university = re.search(r"[一-龥ぁ-んァ-ヶーA-Za-z]+大学", source)
    if university:
        return university.group()
    if "共通テスト" in source:
        return "共通テスト"
    return source


def object_items(value, key):
    items = value.get(key, [])
    if not isinstance(items, list):
        return []
    return [item for item in items if isinstance(item, dict)]


def object_field(value, key):
    fallback = value.get(key)
    return fallback if isinstance(fallback, dict) else {}


def count_strings(counter, values):
    counter.update(value for value in values if isinstance(value, str) and value.strip())


def distribution(values):
    return {"min": min(values), "median": median(values), "max": max(values)}


def university_profile(name, profile_id, rows):
    refs, word_counts, paragraph_counts = [], [], []
    groups = {key: Counter() for key in (
        "text_types", "topics", "grammar_tags",
        "paragraph_roles", "logic_relations", "keywords", "collocations",
        "observed_question_formats", "estimated_question_types",
    )}
    for value, location in rows:
        meta = value["meta"]
        passage = value["text"]["passage"]
        measured_words = count_words(passage)
        recorded_words = meta.get("word_count")
        year = meta.get("year")
        refs.append({
            **location, "year": year if isinstance(year, (str, int)) else None,
            "recorded_words": recorded_words if isinstance(recorded_words, (str, int)) else None,
            "measured_words": measured_words,
            "word_count_matches": str(recorded_words) == str(measured_words),
        })
        word_counts.append(measured_words)
        paragraph_counts.append(len(split_paragraphs(passage)))
        for key, group in (("text_type", "text_types"), ("topic", "topics")):
            count_strings(groups[group], [meta.get(key)])
        for item in object_items(value, "grammar_analysis"):
            tags = item.get("tag_ver2")
            if isinstance(tags, list):
                for tag in set(t for t in tags if isinstance(t, str) and t.strip()):
                    if tag in grammar_tags():
                        groups["grammar_tags"][tag] += 1
        for section, key, field, group in (
            ("structure", "paragraph_roles", "role", "paragraph_roles"),
            ("structure", "logic_relations", "type", "logic_relations"),
            ("vocab_analysis", "keywords", "word", "keywords"),
            ("vocab_analysis", "collocations", "expr", "collocations"),
        ):
            count_strings(groups[group], (item.get(field)
                          for item in object_items(object_field(value, section), key)))
        count_strings(groups["observed_question_formats"],
                      (item.get("format") for item in object_items(value, "questions")))
        question_types = object_field(value, "exam_intent").get("likely_question_types")
        if isinstance(question_types, list):
            count_strings(groups["estimated_question_types"], question_types)
    return {
        "profile_id": profile_id, "university": name, "record_count": len(rows),
        "source_files": sorted({ref["file"] for ref in refs}),
        "references": refs, "words": distribution(word_counts),
        "paragraphs": distribution(paragraph_counts),
        **{key: dict(counts.most_common()) for key, counts in groups.items()},
    }


def design_weights(names, raw):
    if not raw.strip():
        quotient, remainder = divmod(10000, len(names))
        return {name: (quotient + (index < remainder)) / 100
                for index, name in enumerate(names)}, "equal"
    weights = {}
    try:
        for line in raw.splitlines():
            if not line.strip():
                continue
            name, amount = (part.strip() for part in line.rsplit("=", 1))
            if (name in weights
                    or not re.fullmatch(r"[0-9]{1,3}(?:\.[0-9]{1,2})?", amount)):
                raise ValueError
            weight = Decimal(amount)
            if not 0 < weight <= 100:
                raise ValueError
            weights[name] = weight
    except (InvalidOperation, ValueError) as exc:
        raise ValueError("重みは対象名=割合（正数、小数2桁以内）を1行ずつ指定してください。") from exc
    if set(weights) != set(names) or sum(weights.values()) != 100:
        raise ValueError("重みは採用する全対象を1回ずつ指定し、合計を100にしてください。")
    return {name: float(weights[name]) for name in names}, "user_specified"


def prepare_generation(records, reports, source_targets, mode, raw_weights, dimensions,
                       requirements, material_only, high_school):
    if not source_targets or any(not name.strip() for name in source_targets.values()):
        raise ValueError("各出典に参照対象の正式名称を指定してください。")
    names = list(dict.fromkeys(name.strip() for name in source_targets.values()))
    if mode not in MODES:
        raise ValueError("作成モードが不正です。")
    if mode == "single_university" and len(names) != 1:
        raise ValueError("単独型では対象名を1つに揃えてください。")
    if mode != "single_university" and (high_school or len(names) < 2):
        raise ValueError("融合型・ハイブリッド型には大学資料を2校以上指定してください。")
    weights, weight_policy = design_weights(names, raw_weights)
    groups = {name: [] for name in names}
    ids = {name: f"U{index:02}" for index, name in enumerate(names, 1)}
    seen, selected, excluded = set(), [], []
    for value, location in records:
        source = location["source_exam"]
        if source not in source_targets:
            excluded.append({**location, "reason": "source_not_selected"})
            continue
        name = source_targets[source].strip()
        level = value["meta"].get("level_tag")
        if isinstance(level, str) and level.strip() and (level in ("[HS]", "[HS-ADV]")) != high_school:
            raise ValueError(f"入試区分とレベルタグが一致しません（{source}）。")
        identity = (source, str(value["meta"].get("year") or ""), value["text"]["passage"])
        if identity in seen:
            excluded.append({**location, "reason": "duplicate_source_year_passage"})
            continue
        seen.add(identity)
        # Keep the original database and uploaded records intact.
        value = dict(value)
        value["grammar_analysis"] = [
            dict(item, tag_ver2=[tag for tag in item["tag_ver2"]
                                 if isinstance(tag, str) and tag in grammar_tags()]
                 if isinstance(item.get("tag_ver2"), list) else [])
            for item in object_items(value, "grammar_analysis")
        ]
        selected.append(value)
        groups[name].append((value, {**location, "references_jsonl_line": len(selected)}))
    missing_sources = set(source_targets).difference(location["source_exam"] for _, location in records)
    if missing_sources:
        raise ValueError("資料がない出典: " + "、".join(sorted(missing_sources)))
    if mode == "hybrid":
        if set(dimensions) != set(DIMENSIONS):
            raise ValueError("7つの設計次元の参照先を指定してください。")
        sets = {frozenset(refs) for refs in dimensions.values() if refs}
        if len(sets) < 2 or set().union(*sets) != set(names):
            raise ValueError("ハイブリッド型では全対象を参照し、異なる参照先の組合せを2種類以上指定してください。")
        refs_by_dimension = {dim: [ids[name] for name in refs] for dim, refs in dimensions.items()}
    else:
        observed_ids = [
            ids[name] for name in names
            if any(item.get("format") and item["format"] != "unknown"
                   for row, _ in groups[name] for item in object_items(row, "questions"))
        ]
        refs_by_dimension = {dim: list(ids.values()) if dim != "question_format" else observed_ids
                             for dim in DIMENSIONS}
    request = {
        "tag_system": "RGL", "generation_mode": mode, "exam_category": "high_school" if high_school else "university",
        "target_universities": names, "fusion_weights": weights, "weight_policy": weight_policy,
        "dimension_profile_ids": refs_by_dimension,
        "deliverable": "material_only" if material_only else "full_set",
        "requirements": requirements,
    }
    profile = {
        "input_files": reports, "selected_records": len(selected), "excluded_records": excluded,
        "word_count_pattern": WORD_PATTERN, "paragraph_count_rule": "blank_line_separator",
        "university_profiles": [university_profile(name, ids[name], groups[name]) for name in names],
    }
    attachments = {
        "generation_request.json": json_text(request),
        "reference_profiles.json": json_text(profile),
        "references.jsonl": "".join(json.dumps(row, ensure_ascii=False, allow_nan=False) + "\n"
                                    for row in selected),
    }
    return profile, make_zip(GENERATION_FILES, attachments)
