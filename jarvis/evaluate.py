"""Score the local model's action and target on a fixed set of requests."""

import argparse
import json
import sys
from pathlib import Path
from statistics import median
from time import perf_counter

from . import JarvisError
from .config import Project, Settings
from .model import Model, ModelUnavailable, OllamaModel


CASES = Path(__file__).resolve().parents[1] / "evals" / "routing.json"


def evaluate(model: Model, cases: list[dict]) -> list[dict]:
    results = []
    for case in cases:
        expected = {"action": case["action"], "target": case.get("target", "")}
        started = perf_counter()
        error = None
        actual = None
        try:
            decision = model.decide(case["request"], case.get("history", []))
            actual = {"action": decision.action.value, "target": decision.target}
        except ModelUnavailable:
            raise
        except JarvisError as failure:
            error = str(failure)
        results.append({
            "id": case["id"], "passed": actual == expected, "expected": expected,
            "actual": actual, "error": error, "elapsed_ms": round((perf_counter() - started) * 1000, 1),
        })
    return results


def main() -> int:
    parser = argparse.ArgumentParser(description="Run the Jarvis routing evaluation against local Ollama.")
    parser.add_argument("--model", default="llama3", help="an installed local Ollama model tag")
    parser.add_argument("--json", action="store_true", help="print machine-readable results")
    args = parser.parse_args()

    suite = json.loads(CASES.read_text(encoding="utf-8"))
    settings = Settings(
        model=args.model,
        folders={name: Path(name) for name in suite["folders"]},
        projects={name: Project(Path(name), ()) for name in suite["projects"]},
    )
    try:
        results = evaluate(OllamaModel(settings), suite["cases"])
    except ModelUnavailable as error:
        print(f"Evaluation could not start. {error}", file=sys.stderr)
        return 2
    correct = sum(result["passed"] for result in results)
    typical_ms = median(result["elapsed_ms"] for result in results)
    if args.json:
        print(json.dumps({
            "model": args.model, "correct": correct, "total": len(results),
            "median_ms": typical_ms, "results": results,
        }, indent=2))
    else:
        for result in results:
            outcome = "PASS" if result["passed"] else "MISS"
            detail = result["error"] or f"expected {result['expected']}, got {result['actual']}"
            suffix = "" if result["passed"] else f" — {detail}"
            print(f"{outcome}  {result['id']}  ({result['elapsed_ms']:.1f} ms){suffix}")
        print(f"\n{args.model} matched {correct}/{len(results)} cases. Median routing time {typical_ms:.1f} ms.")
    return int(correct != len(results))


if __name__ == "__main__":
    raise SystemExit(main())
