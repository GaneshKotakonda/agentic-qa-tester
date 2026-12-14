
import argparse
import os
import sys
from functools import partial

from runner.config import load_target
from runner.executor import run_test
from runner.preview import preview_context


def main():
    parser = argparse.ArgumentParser(
        description="Agentic QA Tester"
    )

    parser.add_argument(
        "--base-url",
        help="Website URL to test (defaults to QA_BASE_URL or the demo)"
    )

    parser.add_argument(
        "--spec",
        required=True,
        help="JSON test specification"
    )

    parser.add_argument(
        "--output",
        default="artifacts",
        help="Directory for test reports"
    )

    args = parser.parse_args()
    target = None

    try:
        target = load_target(os.environ, base_url=args.base_url)
        report = run_test(
            spec_path=args.spec,
            base_url=target.base_url,
            output_root=args.output,
            browser_context=partial(preview_context, target=target) if target.preview_host else None,
        )

    except Exception as error:
        diagnostic = type(error).__name__ if target and target.preview_host else str(error)
        print(f"Test failed: {diagnostic}", file=sys.stderr)
        return 1

    if report["status"] == "PASS":
        return 0

    return 1


if __name__ == "__main__":
    sys.exit(main())
