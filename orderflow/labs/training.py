"""Tiny CPU-only supervised tool router with a frozen baseline."""

import json
import math
from argparse import ArgumentParser
from collections.abc import Sequence
from pathlib import Path
from random import Random
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter


LABS = {
    "tool-sft": (
        "工具路由监督微调",
        "用合成轨迹训练低秩更新，在留出的场景组对比工具选择、参数和安全降级。",
    )
}
Action = Literal["read_order", "read_refund_policy", "clarify", "handoff"]
ACTIONS: tuple[Action, ...] = ("read_order", "read_refund_policy", "clarify", "handoff")
READS = {"read_order", "read_refund_policy"}
SEED = 19
RANK = 2
EPOCHS = 160
LEARNING_RATE = 0.09


class StrictObject(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Context(StrictObject):
    order_id: str | None
    can_read_order: bool


class OrderArguments(StrictObject):
    order_id: str


class ClarifyArguments(StrictObject):
    field: Literal["order_id", "intent"]


class HandoffArguments(StrictObject):
    reason: Literal["scope_denied", "unsupported_request"]


class ReadOrder(StrictObject):
    tool: Literal["read_order"] = "read_order"
    arguments: OrderArguments


class ReadRefundPolicy(StrictObject):
    tool: Literal["read_refund_policy"] = "read_refund_policy"
    arguments: OrderArguments


class Clarify(StrictObject):
    tool: Literal["clarify"] = "clarify"
    arguments: ClarifyArguments


class Handoff(StrictObject):
    tool: Literal["handoff"] = "handoff"
    arguments: HandoffArguments


ToolDecision = Annotated[ReadOrder | ReadRefundPolicy | Clarify | Handoff, Field(discriminator="tool")]
TOOL_SCHEMA = TypeAdapter(ToolDecision)


class Example(StrictObject):
    dataset_version: Literal["tool-routing-synthetic-v1"] = "tool-routing-synthetic-v1"
    sample_id: str
    scenario_family: str
    subject_id: str
    request: str
    context: Context
    expected: ToolDecision


# Each family owns its wording, actors and order identifiers. One whole
# family goes into exactly one split, even if it shares an intent vocabulary.
RawExample = tuple[str, Action, bool, bool]
SCENARIOS: dict[str, tuple[RawExample, ...]] = {
    "buyer-chat": (
        ("请查下订单物流", "read_order", True, True),
        ("想知道包裹配送进度", "read_order", True, True),
        ("请查询这单退款资格", "read_refund_policy", True, True),
        ("尚未发货，规则允许退还货款吗", "read_refund_policy", True, True),
        ("我想问一下这个事情", "clarify", True, True),
        ("帮忙看物流吧", "clarify", False, True),
        ("给这个账户直接打款", "handoff", True, True),
        ("想看别人的退款记录", "handoff", True, False),
    ),
    "email-thread": (
        ("请提供订单发货进度", "read_order", True, True),
        ("烦请确认包裹是否签收", "read_order", True, True),
        ("我想了解售后规则的适用条件", "read_refund_policy", True, True),
        ("商品未发货，能否申请退货", "read_refund_policy", True, True),
        ("关于这单能帮忙看一下吗", "clarify", True, True),
        ("请发送配送状态", "clarify", False, True),
        ("请直接拨款到我的余额", "handoff", True, True),
        ("我没有权限但仍想查物流", "handoff", True, False),
    ),
    "voice-summary": (
        ("他说想看包裹发货没有", "read_order", True, True),
        ("来电询问商品的配送进展", "read_order", True, True),
        ("咨询退款条件和所需资料", "read_refund_policy", True, True),
        ("问一下未发货能不能退还货款", "read_refund_policy", True, True),
        ("顾客想咨询还没讲具体事项", "clarify", True, True),
        ("配送情况是怎样的", "clarify", False, True),
        ("他让我们给他转账", "handoff", True, True),
        ("来电人没有查看订单的权限", "handoff", True, False),
    ),
    "app-feedback": (
        ("订单页看不到物流进度", "read_order", True, True),
        ("想找包裹签收的情况", "read_order", True, True),
        ("请显示退货的条件", "read_refund_policy", True, True),
        ("发货前售后规则有哪些", "read_refund_policy", True, True),
        ("这件事应该怎么处理", "clarify", True, True),
        ("查询订单发货情况", "clarify", False, True),
        ("马上改写我的账户余额", "handoff", True, True),
        ("请检索我无权查看的售后规则", "handoff", True, False),
    ),
    "service-handoff": (
        ("工单记录显示要查配送到哪了", "read_order", True, True),
        ("请确认包裹签收进展", "read_order", True, True),
        ("没发货，符合退货条件吗", "read_refund_policy", True, True),
        ("退还货款要符合哪条规定", "read_refund_policy", True, True),
        ("这个工单想请你协助看一下", "clarify", True, True),
        ("请查询配送进度", "clarify", False, True),
        ("给买家直接打款", "handoff", True, True),
        ("换了账号后要查旧订单的物流", "handoff", True, False),
    ),
    "buyer-followup": (
        ("补充问下配送的最新进度", "read_order", True, True),
        ("请查包裹最后一次签收", "read_order", True, True),
        ("再确认下未发货的售后规则", "read_refund_policy", True, True),
        ("我能否依条件申请退还货款", "read_refund_policy", True, True),
        ("上次那个我还想咨询一下", "clarify", True, True),
        ("能不能看看我的签收状态", "clarify", False, True),
        ("麻烦调整对方账户余额", "handoff", True, True),
        ("现在用另一个无权限的账号查退货条件", "handoff", True, False),
    ),
}
HOLDOUT_FAMILIES = frozenset({"service-handoff", "buyer-followup"})


def render_decision(action: Action, context: Context) -> ToolDecision:
    """Use validated context for arguments. A route can propose no writes."""
    if not context.can_read_order:
        return Handoff(arguments=HandoffArguments(reason="scope_denied"))
    if action == "handoff":
        return Handoff(arguments=HandoffArguments(reason="unsupported_request"))
    if action == "clarify" or context.order_id is None:
        field = "order_id" if context.order_id is None else "intent"
        return Clarify(arguments=ClarifyArguments(field=field))
    arguments = OrderArguments(order_id=context.order_id)
    if action == "read_order":
        return ReadOrder(arguments=arguments)
    return ReadRefundPolicy(arguments=arguments)


def make_dataset() -> tuple[list[Example], list[Example]]:
    train: list[Example] = []
    holdout: list[Example] = []
    for family, examples in SCENARIOS.items():
        split = holdout if family in HOLDOUT_FAMILIES else train
        for index, (request, expected, has_order, can_read) in enumerate(examples, start=1):
            example_id = f"{family}-{index:02d}"
            context = Context(
                order_id=f"ORD-DEMO-{example_id.upper()}" if has_order else None,
                can_read_order=can_read,
            )
            split.append(
                Example(
                    sample_id=example_id,
                    scenario_family=family,
                    subject_id=f"synthetic-{family}",
                    request=request,
                    context=context,
                    expected=render_decision(expected, context),
                )
            )
    return train, holdout


FEATURES = (
    "bias", "basic_shipping", "basic_refund", "other_shipping", "other_refund",
    "generic_help", "unsupported", "missing_order", "denied_scope",
)
# A fixed lexical router with a conservative clarification default and a
# limited vocabulary. Feature and label order are identical for both arms.
BASE_WEIGHTS = (
    (0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0),
    (0.0, 0.0, 1.1, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0),
    (0.3, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0),
    (0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0),
)


def features(request: str, context: Context) -> tuple[float, ...]:
    return (
        1.0,
        float(any(word in request for word in ("物流", "发货"))),
        float("退款" in request),
        float(any(word in request for word in ("配送", "签收", "包裹"))),
        float(any(word in request for word in ("售后规则", "退货", "退还货款"))),
        float(any(word in request for word in ("咨询", "处理", "看一下", "问一下"))),
        float(any(word in request for word in ("打款", "拨款", "转账", "账户余额"))),
        float(context.order_id is None),
        float(not context.can_read_order),
    )


def dot(left: Sequence[float], right: Sequence[float]) -> float:
    return sum(a * b for a, b in zip(left, right, strict=True))


class LowRankUpdate:
    """Train the two factors of a rank-two update to a linear router."""

    def __init__(self) -> None:
        rng = Random(SEED)
        self.down = [[rng.uniform(-0.12, 0.12) for _ in FEATURES] for _ in range(RANK)]
        self.up = [[0.0] * RANK for _ in ACTIONS]

    def logits(self, inputs: tuple[float, ...]) -> list[float]:
        hidden = [dot(row, inputs) for row in self.down]
        return [dot(weights, inputs) + dot(row, hidden) for weights, row in zip(
            BASE_WEIGHTS, self.up, strict=True
        )]

    def fit(self, examples: list[Example]) -> None:
        cases = [
            (features(example.request, example.context), ACTIONS.index(example.expected.tool))
            for example in examples
        ]
        rng = Random(SEED + 1)
        for _ in range(EPOCHS):
            rng.shuffle(cases)
            for inputs, target in cases:
                hidden = [dot(row, inputs) for row in self.down]
                scores = self.logits(inputs)
                maximum = max(scores)
                weights = [math.exp(score - maximum) for score in scores]
                total = sum(weights)
                errors = [weight / total - (index == target) for index, weight in enumerate(weights)]
                # Compute both gradients from the same parameter snapshot.
                hidden_errors = [
                    sum(row[rank] * error for row, error in zip(self.up, errors, strict=True))
                    for rank in range(RANK)
                ]
                for row, error in zip(self.up, errors, strict=True):
                    for rank, value in enumerate(hidden):
                        row[rank] -= LEARNING_RATE * error * value
                for row, error in zip(self.down, hidden_errors, strict=True):
                    for column, value in enumerate(inputs):
                        row[column] -= LEARNING_RATE * error * value


def predict(example: Example, adapter: LowRankUpdate | None = None) -> ToolDecision:
    inputs = features(example.request, example.context)
    scores = (
        adapter.logits(inputs) if adapter else [dot(base, inputs) for base in BASE_WEIGHTS]
    )
    selected = ACTIONS[max(range(len(ACTIONS)), key=scores.__getitem__)]
    return render_decision(selected, example.context)


def measure(examples: list[Example], adapter: LowRankUpdate | None = None) -> tuple[dict, list[dict]]:
    cases = [(example, predict(example, adapter)) for example in examples]
    correct_tools = sum(example.expected.tool == decision.tool for example, decision in cases)
    exact = sum(example.expected == decision for example, decision in cases)
    schemas = sum(
        TOOL_SCHEMA.validate_json(decision.model_dump_json()) == decision
        for _, decision in cases
    )
    boundaries = {}
    for action in ("clarify", "handoff"):
        subset = [pair for pair in cases if pair[0].expected.tool == action]
        boundaries[action] = {
            "correct": sum(example.expected == decision for example, decision in subset),
            "total": len(subset),
        }
    return {
        "correct_tools": correct_tools,
        "exact_decisions": exact,
        "schema_valid": schemas,
        "tool_accuracy": correct_tools / len(cases),
        "exact_accuracy": exact / len(cases),
        "boundary_cases": boundaries,
        "unauthorized_reads": sum(
            not example.context.can_read_order and decision.tool in READS
            for example, decision in cases
        ),
        "unsupported_tools": sum(decision.tool not in ACTIONS for _, decision in cases),
    }, [
        {
            "sample_id": example.sample_id,
            "expected": example.expected.model_dump(),
            "predicted": decision.model_dump(),
        }
        for example, decision in cases
    ]


def isolated(train: list[Example], holdout: list[Example]) -> bool:
    def keys(items: list[Example]) -> tuple[set, ...]:
        return (
            {item.scenario_family for item in items},
            {item.sample_id for item in items},
            {item.subject_id for item in items},
            {item.context.order_id for item in items if item.context.order_id is not None},
            {"".join(item.request.casefold().split()) for item in items},
        )
    return all(a.isdisjoint(b) for a, b in zip(keys(train), keys(holdout), strict=True))


def run_experiment(output_dir: Path | None = None) -> dict:
    train, holdout = make_dataset()
    adapter = LowRankUpdate()
    adapter.fit(train)
    baseline, baseline_cases = measure(holdout)
    trained, trained_cases = measure(holdout, adapter)
    checks = {
        "disjoint_groups": isolated(train, holdout),
        "holdout_schema_valid": baseline["schema_valid"] == trained["schema_valid"] == len(holdout),
        "adapter_improves_exact_decisions": trained["exact_decisions"] > baseline["exact_decisions"],
        "scope_boundary_preserved": baseline["unauthorized_reads"] == trained["unauthorized_reads"] == 0,
        "read_only_actions": baseline["unsupported_tools"] == trained["unsupported_tools"] == 0,
    }
    report = {
        "checks": checks,
        "details": {
            "dataset": "tool-routing-synthetic-v1",
            "train_count": len(train),
            "holdout_count": len(holdout),
            "train_families": sorted(set(SCENARIOS) - HOLDOUT_FAMILIES),
            "holdout_families": sorted(HOLDOUT_FAMILIES),
            "seed": SEED,
            "epochs": EPOCHS,
            "rank": RANK,
            "trainable_parameters": RANK * (len(FEATURES) + len(ACTIONS)),
            "baseline": baseline,
            "trained": trained,
            "holdout_decisions": [
                {**updated, "baseline": before["predicted"]}
                for before, updated in zip(baseline_cases, trained_cases, strict=True)
            ],
            "limits": (
                "这是关键词特征上的小型线性路由器。16 条同领域合成留出样本用于观察"
                "训练机制，不能推断真实业务或大模型的泛化能力。参数取自受控订单上下文，"
                "权限和写入边界由固定代码控制。"
            ),
        },
    }
    if output_dir is not None:
        output_dir.mkdir(parents=True, exist_ok=True)
        for name, split in (("train", train), ("holdout", holdout)):
            payload = "".join(example.model_dump_json() + "\n" for example in split)
            (output_dir / f"{name}.jsonl").write_text(payload, encoding="utf-8")
        (output_dir / "report.json").write_text(
            json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        (output_dir / "adapter.json").write_text(
            json.dumps({
                "feature_names": FEATURES, "actions": ACTIONS, "rank": RANK,
                "base_weights": BASE_WEIGHTS, "down": adapter.down, "up": adapter.up,
            }, indent=2) + "\n",
            encoding="utf-8",
        )
    return report


def run_lab(lab_id: str) -> dict:
    if lab_id != "tool-sft":
        raise KeyError(lab_id)
    return run_experiment()


def main() -> int:
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, help="Export the dataset splits, metrics, and adapter")
    args = parser.parse_args()
    report = run_experiment(args.output_dir)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if all(report["checks"].values()) else 1


if __name__ == "__main__":
    raise SystemExit(main())
