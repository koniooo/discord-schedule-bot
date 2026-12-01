"""Pick the .env file for a local script: test by default, production on request."""

import argparse
from pathlib import Path

from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parent.parent


def load_env_file_from_args() -> None:
    """Load .env, or .env.production when the script runs with --production."""
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--production",
        action="store_true",
        help="use .env.production (the real server) instead of .env (the test server)",
    )
    args = parser.parse_args()
    env_file = PROJECT_ROOT / (".env.production" if args.production else ".env")
    if not load_dotenv(env_file):
        raise SystemExit(f"{env_file.name} not found or empty")
    print(f"Using {env_file.name}")
