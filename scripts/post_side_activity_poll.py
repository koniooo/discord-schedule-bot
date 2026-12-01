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
    "バトル系": [
        "ルレ：レベリング",
        "ルレ：ハイレベリング",
        "ルレ：討伐・討滅戦",
        "ルレ：メインクエスト",
        "ルレ：アライアンスレイド",
        "フロントライン",
        "アチーブメント対象FATE（ベヒーモス等）",
        "ギルドオーダーコンプ",
        "討伐手帳",
        "探検手帳",
    ],
    "非バトル系": [
        "キーバウンド・ブロウラー（タイピング）",
        "ドマ式麻雀",
        "チョコボレース：カスタムレース",
        "トリプルトライアド：カスタムトーナメント",
        "トレジャーハント（宝の地図）",
        "ゾディアックウェポン製作",
        "アニマウェポン製作",
        "青魔道士ラーニング",
        "SS・ミラプリ",
        "雑談",
    ],
    "挑戦済み蛮神戦（通常アイテムレベルシンク）": [
        "極ガルーダ",
        "極タイタン",
        "極イフリート",
        "極シヴァ",
    ],
}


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
            duration=24,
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
        body=MessageCreateRequest(content="サブ活動候補", poll=first_poll),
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
