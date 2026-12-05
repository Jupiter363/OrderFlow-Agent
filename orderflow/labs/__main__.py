"""List or run available OrderFlow teaching labs."""
from argparse import ArgumentParser
import asyncio
from pathlib import Path

from .routes import EXPERIMENTS, execute_lab


def main() -> int:
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("lab", choices=EXPERIMENTS, nargs="?")
    parser.add_argument("--out", type=Path, help="Write the selected experiment report as JSON")
    args = parser.parse_args()
    if args.lab is None:
        if args.out:
            parser.error("--out requires a lab ID")
        for lab in EXPERIMENTS.values():
            print(lab.info.id, "—", lab.info.title)
        return 0

    report = asyncio.run(execute_lab(EXPERIMENTS[args.lab]))
    data = report.model_dump_json(indent=2)
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(data + "\n", encoding="utf-8")
    print(data)
    return 0 if report.passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
