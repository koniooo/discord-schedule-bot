from pprint import pprint

from dotenv import load_dotenv

from config import get_required_env
from discord_api import ChannelId, get_current_user, post_message


def main() -> None:
    load_dotenv()
    token = get_required_env("DISCORD_BOT_TOKEN")
    channel_id = ChannelId(get_required_env("DISCORD_VOTE_CHANNEL_ID"))
    current_user = get_current_user(token)
    pprint(current_user)
    posted_message = post_message(token, channel_id, {"content": "hello"})
    pprint(posted_message)


if __name__ == "__main__":
    main()
