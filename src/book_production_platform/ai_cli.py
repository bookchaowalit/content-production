"""``book-production ai plan``: ask the Central AI Gateway which model may do a task.

It prints the answer and starts nothing. Without options only local models may be named, for private
data and no money. Needs a read token (scope ``api:read``) in ``AI_GATEWAY_API_READ_TOKEN``.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from dataclasses import asdict

from .brief_adapter_kit.capabilities import DEFAULT_READ_TOKEN_ENV, CapabilityClient
from .brief_adapter_kit.transport import GatewayError

DEFAULT_GATEWAY = "https://api.bookchaowalit.com"


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="book-production ai")
    commands = parser.add_subparsers(dest="command", required=True)
    plan = commands.add_parser("plan", help="which model may do a task, inside these limits; runs nothing")
    plan.add_argument("task", help="a task of the gateway's list, e.g. text_generation or image_generation")
    how = plan.add_mutually_exclusive_group()
    how.add_argument("--policy", choices=("local_only", "economy", "balanced", "premium"), default="local_only")
    how.add_argument("--option", default=None, help="only this option id, or none; in place of --policy")
    plan.add_argument("--units", type=float, default=None, help="pictures, seconds, runs or requests")
    plan.add_argument("--max-usd", type=float, default=0)
    plan.add_argument("--privacy", choices=("public", "internal", "private", "restricted"), default="private")
    plan.add_argument("--commercial", action="store_true", help="only licences cleared for paid work")
    plan.add_argument("--installed", action="append", default=[], help="a local option id this machine has; repeatable")
    plan.add_argument("--gateway-url", default=DEFAULT_GATEWAY)
    plan.add_argument("--token-env", default=DEFAULT_READ_TOKEN_ENV, help="name of the variable that holds the read token")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        answer = CapabilityClient(args.gateway_url, token_env=args.token_env).plan(
            args.task,
            policy="custom" if args.option else args.policy,
            option=args.option,
            units=args.units,
            max_usd=args.max_usd,
            privacy_class=args.privacy,
            commercial=args.commercial,
            installed=args.installed,
        )
    except GatewayError as error:
        print(json.dumps({"status": "rejected", "error": error.error_class}, sort_keys=True), file=sys.stderr)
        return 2
    print(json.dumps(asdict(answer), ensure_ascii=False, sort_keys=True))
    return 0 if answer.selected else 4


if __name__ == "__main__":
    raise SystemExit(main())
