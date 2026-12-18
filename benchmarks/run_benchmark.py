import argparse
import asyncio
import json
import math
import time
from pathlib import Path

import httpx

from training_import.core import normalize_record, validate_record
from training_import.llm import SYSTEM_PROMPT, _json_object, _record_payload
from training_import.schemas import TrainingRecord


FIELDS = ("subject", "training_date", "business_category", "training_type", "provider_or_lecturers", "location")
ATTENDEE_FIELDS = ("name", "employee_no", "company", "position")


def clean(value):
    return "".join(str(value or "").split()).casefold()


def wilson(successes, total):
    if not total:
        return [0.0, 0.0]
    z = 1.96
    p = successes / total
    denominator = 1 + z * z / total
    center = (p + z * z / (2 * total)) / denominator
    margin = z * math.sqrt(p * (1 - p) / total + z * z / (4 * total * total)) / denominator
    return [round(max(0, center - margin), 4), round(min(1, center + margin), 4)]


def compare(case, record):
    expected = case["expected"]
    errors = []
    for field in FIELDS:
        if clean(getattr(record, field)) != clean(expected[field]):
            errors.append({"field": field, "expected": expected[field], "actual": getattr(record, field)})
    remaining = list(record.attendees)
    matched = []
    for wanted in expected["attendees"]:
        index = next((i for i, item in enumerate(remaining) if (
            wanted["employee_no"] and item.employee_no == wanted["employee_no"]
        ) or item.name == wanted["name"]), None)
        if index is None:
            for field in ATTENDEE_FIELDS:
                errors.append({"field": f"attendee.{field}", "expected": wanted[field], "actual": "<missing>"})
            continue
        actual = remaining.pop(index)
        matched.append(actual)
        for field in ATTENDEE_FIELDS:
            if clean(getattr(actual, field)) != clean(wanted[field]):
                errors.append({"field": f"attendee.{field}", "expected": wanted[field], "actual": getattr(actual, field)})
    for extra in remaining:
        errors.append({"field": "attendee.extra", "expected": "<none>", "actual": extra.model_dump()})
    return errors


async def run_case(client, case, base_url, model, semaphore):
    async with semaphore:
        started = time.perf_counter()
        result = {"id": case["id"]}
        try:
            response = await client.post(
                f"{base_url}/chat/completions",
                json={
                    "model": model,
                    "messages": [{"role": "system", "content": SYSTEM_PROMPT}, {"role": "user", "content": _record_payload(case["source"], False)}],
                    "temperature": 0, "max_tokens": 2500, "stream": False, "response_format": {"type": "json_object"},
                },
            )
            response.raise_for_status()
            content = response.json()["choices"][0]["message"]["content"]
            record = normalize_record(TrainingRecord.model_validate(_json_object(content)))
            differences = compare(case, record)
            validation = validate_record(record, source_text=case["source"], enforce_evidence=True)
            result.update({
                "json_valid": True,
                "exact_batch": not differences,
                "differences": differences,
                "silent_bad_batch": bool(differences) and not validation.errors,
                "validation_errors": validation.errors,
                "actual": record.model_dump(),
            })
        except Exception as exc:
            expected_fields = len(FIELDS) + len(case["expected"]["attendees"]) * len(ATTENDEE_FIELDS)
            result.update({
                "json_valid": False, "exact_batch": False,
                "differences": [{"field": "parse", "expected": "valid JSON", "actual": f"{type(exc).__name__}: {exc}"}] * expected_fields,
                "silent_bad_batch": False, "error": f"{type(exc).__name__}: {exc}",
            })
        result["seconds"] = round(time.perf_counter() - started, 3)
        return result


async def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--base-url", default="http://127.0.0.1:10104/v1")
    parser.add_argument("--model", default="deepseek-coder-6.7b")
    parser.add_argument("--concurrency", type=int, default=2)
    parser.add_argument("--output", default="")
    args = parser.parse_args()
    cases = json.loads((Path(__file__).parent / "cases.json").read_text(encoding="utf-8"))
    semaphore = asyncio.Semaphore(args.concurrency)
    async with httpx.AsyncClient(trust_env=False, timeout=180) as client:
        results = await asyncio.gather(*(run_case(client, case, args.base_url.rstrip("/"), args.model, semaphore) for case in cases))
    field_total = sum(len(FIELDS) + len(case["expected"]["attendees"]) * len(ATTENDEE_FIELDS) for case in cases)
    field_errors = sum(len(result["differences"]) for result in results)
    exact = sum(result["exact_batch"] for result in results)
    silent = sum(result["silent_bad_batch"] for result in results)
    summary = {
        "model": args.model,
        "base_url": args.base_url,
        "dataset": "20 synthetic Chinese training notices; no production data",
        "cases": len(cases),
        "json_valid_rate": round(sum(r["json_valid"] for r in results) / len(results), 4),
        "metadata_and_roster_field_accuracy": round(1 - field_errors / field_total, 4),
        "field_accuracy_wilson_95": wilson(field_total - field_errors, field_total),
        "exact_batch_accuracy": round(exact / len(results), 4),
        "exact_batch_error_rate": round(1 - exact / len(results), 4),
        "exact_batch_accuracy_wilson_95": wilson(exact, len(results)),
        "silent_bad_batch_rate_after_rules": round(silent / len(results), 4),
        "field_comparisons": field_total,
        "field_errors": field_errors,
        "average_seconds": round(sum(r["seconds"] for r in results) / len(results), 3),
    }
    output = Path(args.output) if args.output else Path(__file__).parent / f"{args.model.replace(':', '-')}-results.json"
    output.write_text(json.dumps({"summary": summary, "results": results}, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    print(f"results={output}")


if __name__ == "__main__":
    asyncio.run(main())
