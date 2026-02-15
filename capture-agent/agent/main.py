"""Capture Agent entrypoint."""

import asyncio
import logging

from agent.ws_client import run_agent

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)


def main() -> None:
    asyncio.run(run_agent())


if __name__ == "__main__":
    main()
