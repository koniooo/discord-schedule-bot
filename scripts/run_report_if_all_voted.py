import logging
from datetime import UTC, datetime

from config import get_log_level, get_required_env
from discord_api import ChannelId, GuildId, UserId
from env_file import load_env_file_from_args
from jobs import report_if_all_voted


def main() -> None:
    load_env_file_from_args()
    logging.basicConfig(level=get_log_level())
    token = get_required_env("DISCORD_BOT_TOKEN")
    channel_id = ChannelId(get_required_env("DISCORD_VOTE_CHANNEL_ID"))
    guild_id = GuildId(get_required_env("DISCORD_GUILD_ID"))
    master_user_id = UserId(get_required_env("DISCORD_MASTER_USER_ID"))
    report_if_all_voted(token, guild_id, channel_id, master_user_id, datetime.now(UTC))


if __name__ == "__main__":
    main()
