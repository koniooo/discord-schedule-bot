from config import get_required_env
from discord_api import (
    SUPPRESS_NOTIFICATIONS,
    ChannelId,
    MessageCreateRequest,
    PollAnswer,
    PollCreateRequest,
    post_message,
)
from env_file import load_env_file_from_args

ACTIVITIES_BY_CATEGORY = {
    "⚔️ バトル系 ⚔️": [
        "ルレ：レベリング",
        "ルレ：討伐・討滅戦",
        "ルレ：メインクエスト",
        "ルレ：アライアンスレイド",
        "フロントライン",
        "アチーブメント対象FATE（ベヒーモス等）",
        "ギルドオーダーコンプ",
        "青魔道士ラーニング",
        "討伐手帳",
        "モブハント",
    ],
    "🎲 非バトル系 🎲": [
        "キーバウンド・ブロウラー（タイピング）",
        "チョコボレース：カスタムレース",
        "トリプルトライアド：カスタムトーナメント",
        "ドマ式麻雀",
        "トレジャーハント（宝の地図）",
        "ゾディアックウェポン製作",
        "アニマウェポン製作",
        "探検手帳",
        "SS・ミラプリ",
        "雑談",
    ],
    "🐉 挑戦済み討滅・討伐戦 🐉": [
        "極ガルーダ",
        "極タイタン",
        "極イフリート",
        "極シヴァ",
        "究極幻想 アルテマウェポン破壊作戦",
        "アシエン・ナプリアレス",
        "オーディン",
    ],
}

POLL_INTRO = "サブ活動候補アンケート：やってみたいやついくつでも！"
POLL_DURATION_HOURS = 24


def build_poll_answers_from(activities: list[str]) -> list[PollAnswer]:
    return [{"poll_media": {"text": activity}} for activity in activities]


def build_polls_from(
    activities_by_category: dict[str, list[str]],
) -> list[PollCreateRequest]:
    polls: list[PollCreateRequest] = []
    for category, activities in activities_by_category.items():
        poll = PollCreateRequest(
            question={"text": category},
            answers=build_poll_answers_from(activities),
            allow_multiselect=True,
            duration=POLL_DURATION_HOURS,
        )
        polls.append(poll)
    return polls


def main() -> None:
    load_env_file_from_args()
    token = get_required_env("DISCORD_BOT_TOKEN")
    channel_id = ChannelId(get_required_env("DISCORD_SIDE_ACTIVITY_CHANNEL_ID"))

    first_poll, *other_polls = build_polls_from(ACTIVITIES_BY_CATEGORY)
    post_message(
        token,
        channel_id,
        body=MessageCreateRequest(
            content=POLL_INTRO,
            poll=first_poll,
        ),
    )
    for poll in other_polls:
        post_message(
            token,
            channel_id,
            body=MessageCreateRequest(
                content="", poll=poll, flags=SUPPRESS_NOTIFICATIONS
            ),
        )


if __name__ == "__main__":
    main()
