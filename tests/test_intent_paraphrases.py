from pathlib import Path
from typing import get_args

import pytest
from pydantic import BaseModel, ConfigDict, ValidationError

from orderflow.intent import ModelIntent, offline_intent
from orderflow.models import Intent


DATASET = Path(__file__).resolve().parents[1] / "orderflow/labs/datasets/intent-paraphrases-v1.jsonl"


class Example(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    request: str
    expected: Intent


EXAMPLES = [
    Example.model_validate_json(line)
    for line in DATASET.read_text(encoding="utf-8").splitlines()
    if line.strip()
]


def test_dataset_has_distinct_requests_across_all_supported_intents():
    assert len({item.request for item in EXAMPLES}) == len(EXAMPLES) >= 45
    assert {item.expected for item in EXAMPLES} == set(get_args(Intent))


@pytest.mark.parametrize("example", EXAMPLES, ids=lambda item: item.request)
def test_offline_paraphrase_routes(example):
    assert offline_intent(example.request) == example.expected


@pytest.mark.parametrize("intent", get_args(Intent))
def test_model_contract_accepts_all_supported_labels(intent):
    assert ModelIntent.model_validate({"intent": intent}).intent == intent


@pytest.mark.parametrize("decision", [
    {"intent": "execute_cancellation"},
    {"intent": "delivery_change", "arguments": {"address": "fictional"}},
    {"intent": ["tracking", "refund"]},
])
def test_model_contract_rejects_side_effect_commands_and_multiple_routes(decision):
    with pytest.raises(ValidationError):
        ModelIntent.model_validate(decision)
