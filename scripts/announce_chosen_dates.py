import datetime
from pprint import pprint

from config import get_required_env
from discord_api import ChannelId, Message, MessageCreateRequest, post_message
from env_file import load_env_file_from_args
from schedule import format_date_with_weekday

ANNOUNCEMENT_HEADING = "⚔️ 次回活動日 ⚔️"


def announce_chosen_dates(
    token: str, channel_id: ChannelId, chosen_dates: list[datetime.date]
) -> Message:
    if len(chosen_dates) not in (1, 2):
        raise ValueError(f"Expected 1 or 2 chosen dates, got {chosen_dates!r}")
    date_lines = [
        f"- {format_date_with_weekday(chosen_date)}" for chosen_date in chosen_dates
    ]
    return post_message(
        token,
        channel_id,
        MessageCreateRequest(content="\n".join([ANNOUNCEMENT_HEADING, *date_lines])),
    )


def main() -> None:
    load_env_file_from_args()
    token = get_required_env("DISCORD_BOT_TOKEN")
    chosen_date_channel_id = ChannelId(
        get_required_env("DISCORD_CHOSEN_DATE_CHANNEL_ID")
    )
    message = announce_chosen_dates(
        token,
        chosen_date_channel_id,
        [
            datetime.date(2026, 12, 3),
            datetime.date(2026, 12, 6),
        ],
    )
    pprint(message)


if __name__ == "__main__":
    main()
