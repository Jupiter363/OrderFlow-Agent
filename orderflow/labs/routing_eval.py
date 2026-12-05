"""Evaluate the offline router on versioned Chinese and English paraphrases."""
from argparse import ArgumentParser
from collections import Counter, defaultdict
import json
from pathlib import Path
from typing import get_args

from pydantic import BaseModel, ConfigDict, Field

from orderflow.intent import offline_intent
from orderflow.models import Intent


DATASET = Path(__file__).with_name("datasets") / "intent-paraphrases-v1.jsonl"


class Paraphrase(BaseModel):
    model_config = ConfigDict(extra="forbid")

    request: str = Field(min_length=1, max_length=400)
    expected: Intent


def evaluate_routing(dataset: Path = DATASET) -> dict:
    examples = [
        Paraphrase.model_validate_json(line)
        for line in dataset.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    if not examples:
        raise ValueError("The intent dataset contains no examples.")
    groups = defaultdict(Counter)
    mismatches = []
    for example in examples:
        predicted = offline_intent(example.request)
        groups[example.expected]["total"] += 1
        if predicted == example.expected:
            groups[example.expected]["passed"] += 1
        else:
            mismatches.append({
                "request": example.request,
                "expected": example.expected,
                "predicted": predicted,
            })
    supported = set(get_args(Intent))
    return {
        "dataset": dataset.stem,
        "mode": "offline",
        "total": len(examples),
        "passed": len(examples) - len(mismatches),
        "by_intent": {
            label: {"passed": counts["passed"], "total": counts["total"]}
            for label, counts in sorted(groups.items())
        },
        "missing_intents": sorted(supported - groups.keys()),
        "mismatches": mismatches,
    }


def main() -> int:
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", type=Path, default=DATASET, help="UTF-8 JSONL with request and expected intent")
    parser.add_argument("--out", type=Path, help="Write the classification report as JSON")
    args = parser.parse_args()
    report = evaluate_routing(args.dataset)
    data = json.dumps(report, ensure_ascii=False, indent=2)
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(data + "\n", encoding="utf-8")
    print(data)
    return int(bool(report["mismatches"]))


if __name__ == "__main__":
    raise SystemExit(main())
