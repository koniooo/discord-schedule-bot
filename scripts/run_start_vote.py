import logging
from datetime import datetime

from config import get_log_level, get_required_env
from discord_api import ChannelId
from env_file import load_env_file_from_args
from jobs import start_vote
from schedule import JST
from vote_timing import BREAK_PERIODS


def main() -> None:
    load_env_file_from_args()
    logging.basicConfig(level=get_log_level())
    token = get_required_env("DISCORD_BOT_TOKEN")
    channel_id = ChannelId(get_required_env("DISCORD_VOTE_CHANNEL_ID"))

    start_vote(token, channel_id, datetime.now(JST).date(), BREAK_PERIODS)


if __name__ == "__main__":
    main()
