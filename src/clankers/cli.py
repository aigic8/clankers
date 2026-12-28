from __future__ import annotations

import argparse
import asyncio
import sys
from collections.abc import Sequence
from typing import cast

from pydantic import ValidationError

from .config import load_settings
from .logging_setup import setup_logging
from .runner import run_once
from .scheduler import daemon_loop
from .state import StateStore


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="clankers",
        description="Run ClickUp #AI tasks through an Open Terminal ACP agent.",
    )
    parser.add_argument(
        "--env-file",
        default=".env",
        help="Path to the .env file with configuration (default: .env).",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)
    subparsers.add_parser(
        "run-once", help="Fetch tasks and run matching ones once, then exit."
    )
    subparsers.add_parser(
        "daemon", help="Stay running and execute once every day at the configured UTC time."
    )
    return parser


async def _run_async(env_file: str, command: str) -> int:
    try:
        settings = load_settings(env_file)
    except ValidationError as exc:
        print(f"Configuration validation failed:\n{exc}", file=sys.stderr)
        return 2

    logger = setup_logging(settings.log_level)
    state = StateStore(settings.state_file)
    try:
        state.load()
    except ValueError as exc:
        logger.error(
            "state_load_failed",
            extra={"state_file": str(settings.state_file), "error": str(exc)},
            exc_info=True,
        )
        return 2

    if command == "run-once":
        try:
            summary = await run_once(settings, logger, state)
        except Exception as exc:
            logger.error(
                "run_failed",
                extra={"error_type": type(exc).__name__, "error": str(exc)},
                exc_info=True,
            )
            return 1
        return 0 if summary.failed == 0 else 1

    if command == "daemon":
        try:
            await daemon_loop(settings, logger, state)
        except KeyboardInterrupt:
            logger.info("daemon_stopped")
            return 0
        return 0

    logger.error("unknown_command", extra={"command": command})
    return 2


def main(argv: Sequence[str] | None = None) -> None:
    parser = build_parser()
    args = parser.parse_args(argv)
    env_file = cast(str, args.env_file)
    command = cast(str, args.command)
    try:
        exit_code = asyncio.run(_run_async(env_file, command))
    except KeyboardInterrupt:
        exit_code = 130
    raise SystemExit(exit_code)
