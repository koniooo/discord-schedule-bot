import logging
from datetime import UTC, date, datetime, timedelta

import pytest

import jobs
from discord_api import (
    AnswerId,
    AutoArchiveDuration,
    Channel,
    ChannelId,
    DiscordApiError,
    DiscordNetworkError,
    GuildId,
    GuildMember,
    Message,
    MessageCreateRequest,
    MessageId,
    Reaction,
    User,
    UserId,
)
from jobs import close_vote, report_if_all_voted, send_reminders, start_vote
from schedule import get_seven_days_from, get_week_after_nearest_monday
from vote import build_poll_answers, build_vote_message

type Call = tuple[object, ...]

# Tue 11/24 12:00 JST. Every vote message from make_vote_message closes at this time.
POLL_EXPIRES_AT = datetime(2026, 11, 24, 3, 0, tzinfo=UTC)


def make_discord_api_error(
    status: int, reason: str, discord_code: int | None, message: str | None
) -> DiscordApiError:
    return DiscordApiError(
        method="POST",
        path="/api/v10/x",
        status=status,
        reason=reason,
        discord_code=discord_code,
        message=message,
        body=b"",
    )


def make_vote_message(
    *,
    reactions: list[Reaction] | None = None,
    has_thread: bool = True,
    thread_locked: bool = False,
    thread_archived: bool = False,
    answer_texts: list[str] | None = None,
) -> Message:
    if answer_texts is None:
        # Two answers are enough for the jobs that don't check the candidate days.
        answer_texts = ["11/30 (月)", "どの日も難しい"]
    vote_message: Message = {
        "id": MessageId("3000"),
        "author": {"id": UserId("4000"), "bot": True},
        "poll": {
            "answers": [
                {"answer_id": AnswerId(answer_id), "poll_media": {"text": text}}
                for answer_id, text in enumerate(answer_texts, start=1)
            ],
            "expiry": POLL_EXPIRES_AT.isoformat(),
        },
    }
    if reactions is not None:
        vote_message["reactions"] = reactions
    if has_thread:
        vote_message["thread"] = {
            "name": "11/30-12/6 💬コメント",
            "thread_metadata": {"archived": thread_archived, "locked": thread_locked},
        }
    return vote_message


class FakeDiscord:
    """Replaces the Discord API functions used by jobs and records every call."""

    def __init__(self) -> None:
        self.calls: list[Call] = []
        self.posted_messages: list[tuple[ChannelId, MessageCreateRequest]] = []
        self.messages: list[Message] = [make_vote_message()]
        self.voters_by_answer_id: dict[AnswerId, list[User]] = {}
        self.members: list[GuildMember] = [
            {"user": {"id": UserId("4000"), "bot": True}},
            # Names let the tests check that logs show display names, not ids.
            # 4001's nick differs from the username, so the logs must use the nick.
            {"nick": "Alice", "user": {"id": UserId("4001"), "username": "alice"}},
            {"user": {"id": UserId("4002"), "username": "bob"}},
        ]
        # One DM channel per user, so a test can make the DM to one user fail.
        self.dm_channel_ids: dict[UserId, ChannelId] = {
            UserId("4001"): ChannelId("2101"),
            UserId("4002"): ChannelId("2102"),
            UserId("4003"): ChannelId("2001"),
        }
        self.post_message_errors: dict[ChannelId, Exception] = {}
        self.start_thread_error: Exception | None = None

    def get_channel_messages(self, _token: str, channel_id: ChannelId) -> list[Message]:
        self.calls.append(("get_channel_messages", channel_id))
        return self.messages

    def get_current_user(self, _token: str) -> User:
        self.calls.append(("get_current_user",))
        return {"id": UserId("4000"), "bot": True}

    def get_answer_voters(
        self,
        _token: str,
        channel_id: ChannelId,
        message_id: MessageId,
        answer_id: AnswerId,
    ) -> list[User]:
        self.calls.append(("get_answer_voters", channel_id, message_id, answer_id))
        return self.voters_by_answer_id.get(answer_id, [])

    def list_guild_members(self, _token: str, guild_id: GuildId) -> list[GuildMember]:
        self.calls.append(("list_guild_members", guild_id))
        return self.members

    def create_dm_channel(self, _token: str, recipient_id: UserId) -> Channel:
        self.calls.append(("create_dm_channel", recipient_id))
        return {"id": self.dm_channel_ids[recipient_id]}

    def post_message(
        self, _token: str, channel_id: ChannelId, body: MessageCreateRequest
    ) -> Message:
        self.calls.append(("post_message", channel_id))
        if channel_id in self.post_message_errors:
            raise self.post_message_errors[channel_id]
        self.posted_messages.append((channel_id, body))
        return {"id": MessageId("3001"), "author": {"id": UserId("4000")}}

    def add_reaction(
        self, _token: str, channel_id: ChannelId, message_id: MessageId, emoji: str
    ) -> None:
        self.calls.append(("add_reaction", channel_id, message_id, emoji))

    def start_thread_from_message(
        self,
        _token: str,
        channel_id: ChannelId,
        message_id: MessageId,
        name: str,
        auto_archive_duration: AutoArchiveDuration,
    ) -> Channel:
        self.calls.append(
            (
                "start_thread_from_message",
                channel_id,
                message_id,
                name,
                auto_archive_duration,
            )
        )
        if self.start_thread_error is not None:
            raise self.start_thread_error
        return {"id": ChannelId(message_id)}

    def modify_thread(
        self, _token: str, thread_id: ChannelId, *, locked: bool, archived: bool
    ) -> Channel:
        self.calls.append(("modify_thread", thread_id, locked, archived))
        return {"id": thread_id}

    def call_names(self) -> list[object]:
        return [call[0] for call in self.calls]


@pytest.fixture
def fake_discord(monkeypatch: pytest.MonkeyPatch) -> FakeDiscord:
    fake = FakeDiscord()
    monkeypatch.setattr(jobs, "get_channel_messages", fake.get_channel_messages)
    monkeypatch.setattr(jobs, "get_current_user", fake.get_current_user)
    monkeypatch.setattr(jobs, "get_answer_voters", fake.get_answer_voters)
    monkeypatch.setattr(jobs, "list_guild_members", fake.list_guild_members)
    monkeypatch.setattr(jobs, "create_dm_channel", fake.create_dm_channel)
    monkeypatch.setattr(jobs, "post_message", fake.post_message)
    monkeypatch.setattr(jobs, "add_reaction", fake.add_reaction)
    monkeypatch.setattr(jobs, "modify_thread", fake.modify_thread)
    monkeypatch.setattr(
        jobs, "start_thread_from_message", fake.start_thread_from_message
    )
    return fake


# Sun 11/22: the vote is for Mon 11/30 - Sun 12/6.
START_VOTE_TODAY = date(2026, 11, 22)


def answer_texts_for(today: date) -> list[str]:
    candidate_days = get_week_after_nearest_monday(today)
    return [
        answer["poll_media"]["text"] for answer in build_poll_answers(candidate_days)
    ]


def run_start_vote() -> None:
    start_vote("dummy-token", ChannelId("2000"), START_VOTE_TODAY, [])


def test_start_vote_posts_vote_message_and_starts_comment_thread(
    fake_discord: FakeDiscord, caplog: pytest.LogCaptureFixture
) -> None:
    fake_discord.messages = []
    caplog.set_level(logging.INFO, logger="jobs")

    run_start_vote()

    candidate_days = get_week_after_nearest_monday(START_VOTE_TODAY)
    assert fake_discord.calls == [
        ("get_channel_messages", "2000"),
        ("get_current_user",),
        ("post_message", "2000"),
        ("start_thread_from_message", "2000", "3001", "11/30-12/6 💬コメント", 10080),
    ]
    assert fake_discord.posted_messages == [
        ("2000", build_vote_message(candidate_days))
    ]
    assert caplog.messages == [
        "Vote 3001 (11/30-12/6): posted",
        "Vote 3001 (11/30-12/6): started thread '11/30-12/6 💬コメント'",
    ]


def test_start_vote_posts_new_vote_when_latest_vote_is_for_another_week(
    fake_discord: FakeDiscord,
) -> None:
    # Last week's vote (11/23-11/29) is the newest one in the channel.
    fake_discord.messages = [
        make_vote_message(answer_texts=answer_texts_for(date(2026, 11, 15)))
    ]

    run_start_vote()

    assert fake_discord.call_names() == [
        "get_channel_messages",
        "get_current_user",
        "post_message",
        "start_thread_from_message",
    ]


def test_start_vote_does_nothing_when_this_weeks_vote_has_a_thread(
    fake_discord: FakeDiscord, caplog: pytest.LogCaptureFixture
) -> None:
    fake_discord.messages = [
        make_vote_message(answer_texts=answer_texts_for(START_VOTE_TODAY))
    ]
    caplog.set_level(logging.INFO, logger="jobs")

    run_start_vote()

    assert fake_discord.call_names() == ["get_channel_messages", "get_current_user"]
    assert caplog.messages == [
        "Vote 3000 (11/30-12/6): already posted; reusing it",
        "Vote 3000 (11/30-12/6): already has a thread",
    ]


def test_start_vote_only_starts_thread_when_this_weeks_vote_has_none(
    fake_discord: FakeDiscord, caplog: pytest.LogCaptureFixture
) -> None:
    # A retried run after posting the vote worked but starting the thread failed.
    fake_discord.messages = [
        make_vote_message(
            answer_texts=answer_texts_for(START_VOTE_TODAY), has_thread=False
        )
    ]
    caplog.set_level(logging.INFO, logger="jobs")

    run_start_vote()

    assert fake_discord.calls == [
        ("get_channel_messages", "2000"),
        ("get_current_user",),
        ("start_thread_from_message", "2000", "3000", "11/30-12/6 💬コメント", 10080),
    ]
    assert caplog.messages == [
        "Vote 3000 (11/30-12/6): already posted; reusing it",
        "Vote 3000 (11/30-12/6): started thread '11/30-12/6 💬コメント'",
    ]


def test_start_vote_raises_when_starting_thread_fails(
    fake_discord: FakeDiscord,
) -> None:
    fake_discord.messages = []
    fake_discord.start_thread_error = make_discord_api_error(
        500, "Internal Server Error", None, None
    )

    # The error goes up so the scheduler retries; the retry reuses the posted vote.
    with pytest.raises(DiscordApiError):
        run_start_vote()

    assert fake_discord.call_names()[-2:] == [
        "post_message",
        "start_thread_from_message",
    ]


NEW_YEAR_BREAK = (date(2026, 12, 26), date(2027, 1, 5))


def test_start_vote_leaves_break_days_out_of_the_vote(
    fake_discord: FakeDiscord, caplog: pytest.LogCaptureFixture
) -> None:
    fake_discord.messages = []
    caplog.set_level(logging.INFO, logger="jobs")

    # Sun 12/13: the vote is for Mon 12/21 - Sun 12/27; 12/26 and 12/27 are off.
    start_vote("dummy-token", ChannelId("2000"), date(2026, 12, 13), [NEW_YEAR_BREAK])

    days_before_break = get_seven_days_from(date(2026, 12, 21))[:5]  # 12/21 - 12/25
    assert fake_discord.posted_messages == [
        ("2000", build_vote_message(days_before_break))
    ]
    assert fake_discord.calls[-1] == (
        "start_thread_from_message",
        "2000",
        "3001",
        "12/21-25 💬コメント",
        10080,
    )
    assert caplog.messages == [
        "Vote 3001 (12/21-25): posted",
        "Vote 3001 (12/21-25): started thread '12/21-25 💬コメント'",
    ]


def test_start_vote_posts_nothing_when_every_day_is_a_break(
    fake_discord: FakeDiscord, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO, logger="jobs")

    # Sun 12/20: the vote would be for Mon 12/28 - Sun 1/3, all inside the break.
    start_vote("dummy-token", ChannelId("2000"), date(2026, 12, 20), [NEW_YEAR_BREAK])

    assert fake_discord.calls == []
    assert caplog.messages == ["Week 12/28-1/3: every day is a break; no vote posted"]


def run_report_if_all_voted(now: datetime) -> None:
    report_if_all_voted(
        "dummy-token", GuildId("1001"), ChannelId("2000"), UserId("4003"), now
    )


def test_report_if_all_voted_dms_master_then_marks_vote_when_everyone_voted(
    fake_discord: FakeDiscord, caplog: pytest.LogCaptureFixture
) -> None:
    fake_discord.voters_by_answer_id = {
        AnswerId(1): [{"id": UserId("4001")}],
        AnswerId(2): [{"id": UserId("4002")}],
    }
    caplog.set_level(logging.INFO, logger="jobs")

    run_report_if_all_voted(POLL_EXPIRES_AT - timedelta(days=1))

    assert fake_discord.calls == [
        ("get_channel_messages", "2000"),
        ("get_current_user",),
        ("get_answer_voters", "2000", "3000", 1),
        ("get_answer_voters", "2000", "3000", 2),
        ("list_guild_members", "1001"),
        ("create_dm_channel", "4003"),
        ("post_message", "2001"),
        ("add_reaction", "2000", "3000", "✅"),
    ]
    assert len(fake_discord.posted_messages) == 1
    report_content = fake_discord.posted_messages[0][1]["content"]
    # Two humans: the bot member must not be counted.
    assert report_content.startswith("2人全員が投票した")
    assert "https://discord.com/channels/1001/3000" in report_content
    assert caplog.messages == [
        "Vote 3000 (11/30-12/6): 2/2 members have voted",
        "Vote 3000 (11/30-12/6): sent the all-voted report to the master",
    ]


def test_report_if_all_voted_does_not_report_while_someone_has_not_voted(
    fake_discord: FakeDiscord,
) -> None:
    fake_discord.voters_by_answer_id = {AnswerId(1): [{"id": UserId("4001")}]}

    run_report_if_all_voted(POLL_EXPIRES_AT - timedelta(days=1))

    assert fake_discord.call_names() == [
        "get_channel_messages",
        "get_current_user",
        "get_answer_voters",
        "get_answer_voters",
        "list_guild_members",
    ]


def test_report_if_all_voted_logs_how_many_human_members_have_voted(
    fake_discord: FakeDiscord, caplog: pytest.LogCaptureFixture
) -> None:
    fake_discord.voters_by_answer_id = {AnswerId(1): [{"id": UserId("4001")}]}
    caplog.set_level(logging.INFO, logger="jobs")

    run_report_if_all_voted(POLL_EXPIRES_AT - timedelta(days=1))

    assert "Vote 3000 (11/30-12/6): 1/2 members have voted" in caplog.messages


def test_report_if_all_voted_links_to_vote_message_without_thread(
    fake_discord: FakeDiscord, caplog: pytest.LogCaptureFixture
) -> None:
    fake_discord.messages = [make_vote_message(has_thread=False)]
    fake_discord.voters_by_answer_id = {
        AnswerId(1): [{"id": UserId("4001")}, {"id": UserId("4002")}]
    }
    caplog.set_level(logging.INFO, logger="jobs")

    run_report_if_all_voted(POLL_EXPIRES_AT - timedelta(days=1))

    assert "Vote 3000 (no thread): 2/2 members have voted" in caplog.messages
    assert (
        "Vote 3000 (no thread): linking to the vote message instead of the thread"
        in caplog.messages
    )
    assert fake_discord.call_names()[-3:] == [
        "create_dm_channel",
        "post_message",
        "add_reaction",
    ]
    assert len(fake_discord.posted_messages) == 1
    report_content = fake_discord.posted_messages[0][1]["content"]
    assert "https://discord.com/channels/1001/2000/3000" in report_content


def test_report_if_all_voted_does_nothing_when_already_reported(
    fake_discord: FakeDiscord, caplog: pytest.LogCaptureFixture
) -> None:
    fake_discord.messages = [
        make_vote_message(reactions=[{"me": True, "emoji": {"name": "✅"}}])
    ]
    fake_discord.voters_by_answer_id = {
        AnswerId(1): [{"id": UserId("4001")}, {"id": UserId("4002")}]
    }
    caplog.set_level(logging.DEBUG, logger="jobs")

    run_report_if_all_voted(POLL_EXPIRES_AT - timedelta(days=1))

    assert fake_discord.call_names() == ["get_channel_messages", "get_current_user"]
    assert caplog.messages == [
        "Vote 3000 (11/30-12/6): already sent the all-voted report"
    ]


def test_report_if_all_voted_does_nothing_at_poll_expiry(
    fake_discord: FakeDiscord, caplog: pytest.LogCaptureFixture
) -> None:
    fake_discord.voters_by_answer_id = {
        AnswerId(1): [{"id": UserId("4001")}, {"id": UserId("4002")}]
    }
    caplog.set_level(logging.DEBUG, logger="jobs")

    run_report_if_all_voted(POLL_EXPIRES_AT)

    assert fake_discord.call_names() == ["get_channel_messages", "get_current_user"]
    assert caplog.messages == ["Vote 3000 (11/30-12/6): the poll has already closed"]


def test_report_if_all_voted_reports_one_second_before_poll_expiry(
    fake_discord: FakeDiscord,
) -> None:
    fake_discord.voters_by_answer_id = {
        AnswerId(1): [{"id": UserId("4001")}, {"id": UserId("4002")}]
    }

    run_report_if_all_voted(POLL_EXPIRES_AT - timedelta(seconds=1))

    assert fake_discord.call_names()[-3:] == [
        "create_dm_channel",
        "post_message",
        "add_reaction",
    ]


def test_report_if_all_voted_warns_without_vote_message(
    fake_discord: FakeDiscord, caplog: pytest.LogCaptureFixture
) -> None:
    fake_discord.messages = []

    run_report_if_all_voted(POLL_EXPIRES_AT - timedelta(days=1))

    assert fake_discord.call_names() == ["get_channel_messages", "get_current_user"]
    assert "No vote message found in channel 2000" in caplog.messages


def test_report_if_all_voted_does_not_mark_vote_when_dm_fails(
    fake_discord: FakeDiscord,
) -> None:
    fake_discord.voters_by_answer_id = {
        AnswerId(1): [{"id": UserId("4001")}, {"id": UserId("4002")}]
    }
    fake_discord.post_message_errors = {
        ChannelId("2001"): make_discord_api_error(
            500, "Internal Server Error", None, None
        )
    }

    with pytest.raises(DiscordApiError):
        run_report_if_all_voted(POLL_EXPIRES_AT - timedelta(days=1))

    assert "add_reaction" not in fake_discord.call_names()


def run_send_reminders(now: datetime) -> None:
    send_reminders(
        "dummy-token", GuildId("1001"), ChannelId("2000"), UserId("4003"), now
    )


def test_send_reminders_dms_each_human_non_voter(
    fake_discord: FakeDiscord, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO, logger="jobs")

    run_send_reminders(POLL_EXPIRES_AT - timedelta(days=1))

    assert fake_discord.calls == [
        ("get_channel_messages", "2000"),
        ("get_current_user",),
        ("get_answer_voters", "2000", "3000", 1),
        ("get_answer_voters", "2000", "3000", 2),
        ("list_guild_members", "1001"),
        ("create_dm_channel", "4001"),
        ("post_message", "2101"),
        ("create_dm_channel", "4002"),
        ("post_message", "2102"),
        ("create_dm_channel", "4003"),
        ("post_message", "2001"),
    ]
    assert [channel_id for channel_id, _ in fake_discord.posted_messages] == [
        "2101",
        "2102",
        "2001",
    ]
    for _, reminder_message in fake_discord.posted_messages[:2]:
        assert (
            "https://discord.com/channels/1001/2000/3000" in reminder_message["content"]
        )
    # Nobody failed, so the "not sent to" part is left out.
    assert (
        "Vote 3000 (11/30-12/6): sent 2/2 reminder DMs; sent to: Alice, bob"
        in caplog.messages
    )
    # Every DM worked, so there is no reply in the vote channel to log.
    assert (
        "Vote 3000 (11/30-12/6): posted a reminder in the vote channel"
        not in caplog.messages
    )


def test_send_reminders_does_nothing_when_everyone_voted(
    fake_discord: FakeDiscord, caplog: pytest.LogCaptureFixture
) -> None:
    fake_discord.voters_by_answer_id = {
        AnswerId(1): [{"id": UserId("4001")}, {"id": UserId("4002")}]
    }
    caplog.set_level(logging.INFO, logger="jobs")

    run_send_reminders(POLL_EXPIRES_AT - timedelta(days=1))

    assert "create_dm_channel" not in fake_discord.call_names()
    assert "post_message" not in fake_discord.call_names()
    assert (
        "Vote 3000 (11/30-12/6): everyone has voted; no reminders needed"
        in caplog.messages
    )


def test_send_reminders_warns_when_poll_is_closed(
    fake_discord: FakeDiscord, caplog: pytest.LogCaptureFixture
) -> None:
    run_send_reminders(POLL_EXPIRES_AT)

    assert fake_discord.call_names() == ["get_channel_messages", "get_current_user"]
    assert (
        "Vote 3000 (11/30-12/6): the poll has already closed; no reminders sent"
        in caplog.messages
    )


@pytest.mark.parametrize(
    ("discord_code", "expected_summary"),
    [
        # Seen on the test server when a member blocked the bot.
        pytest.param(
            50007,
            "Vote 3000 (11/30-12/6): sent 1/2 reminder DMs; sent to: bob; "
            "not sent to: Alice (403 Forbidden / Discord code 50007)",
            id="cannot_send_messages_to_user",
        ),
        # Seen on the test server when a member turned off DMs for the server.
        pytest.param(
            50278,
            "Vote 3000 (11/30-12/6): sent 1/2 reminder DMs; sent to: bob; "
            "not sent to: Alice (403 Forbidden / Discord code 50278)",
            id="no_mutual_guilds",
        ),
    ],
)
def test_send_reminders_replies_in_vote_channel_when_a_dm_is_closed(
    discord_code: int,
    expected_summary: str,
    fake_discord: FakeDiscord,
    caplog: pytest.LogCaptureFixture,
) -> None:
    # The first member's DMs are closed, so the second member proves the loop goes on.
    fake_discord.post_message_errors = {
        ChannelId("2101"): make_discord_api_error(403, "Forbidden", discord_code, None)
    }
    caplog.set_level(logging.INFO, logger="jobs")

    run_send_reminders(POLL_EXPIRES_AT - timedelta(days=1))

    assert [channel_id for channel_id, _ in fake_discord.posted_messages] == [
        "2102",
        "2001",
        "2000",
    ]
    vote_channel_reminder_message = fake_discord.posted_messages[2][1]
    assert vote_channel_reminder_message.get("message_reference") == {
        "message_id": "3000"
    }
    # Closed DMs are not errors: no failure line, only the summary, the report
    # to the master and the reply.
    assert caplog.messages == [
        expected_summary,
        "Vote 3000 (11/30-12/6): sent the reminder summary to the master",
        "Vote 3000 (11/30-12/6): posted a reminder in the vote channel",
    ]


def test_send_reminders_logs_the_channel_reply_only_after_posting_it(
    fake_discord: FakeDiscord, caplog: pytest.LogCaptureFixture
) -> None:
    fake_discord.post_message_errors = {
        ChannelId("2101"): make_discord_api_error(403, "Forbidden", 50007, None),
        ChannelId("2000"): make_discord_api_error(
            500, "Internal Server Error", None, None
        ),
    }
    caplog.set_level(logging.INFO, logger="jobs")

    with pytest.raises(DiscordApiError):
        run_send_reminders(POLL_EXPIRES_AT - timedelta(days=1))

    # The summary and the master's report come before the reply, so they
    # survive the failed post.
    assert caplog.messages == [
        "Vote 3000 (11/30-12/6): sent 1/2 reminder DMs; sent to: bob; "
        "not sent to: Alice (403 Forbidden / Discord code 50007)",
        "Vote 3000 (11/30-12/6): sent the reminder summary to the master",
    ]


def test_send_reminders_replies_once_when_several_dms_fail(
    fake_discord: FakeDiscord, caplog: pytest.LogCaptureFixture
) -> None:
    # One closed DM and one other error: both kinds lead to the same single reply.
    fake_discord.post_message_errors = {
        ChannelId("2101"): make_discord_api_error(
            403, "Forbidden", 50007, "Cannot send messages to this user"
        ),
        ChannelId("2102"): make_discord_api_error(
            500, "Internal Server Error", None, None
        ),
    }
    caplog.set_level(logging.INFO, logger="jobs")

    run_send_reminders(POLL_EXPIRES_AT - timedelta(days=1))

    # The master's report, then one reply for all failed DMs, not one per member.
    assert [channel_id for channel_id, _ in fake_discord.posted_messages] == [
        "2001",
        "2000",
    ]
    # Nobody got a DM, so the "sent to" part is left out.
    assert (
        "Vote 3000 (11/30-12/6): sent 0/2 reminder DMs; not sent to: "
        "Alice (403 Forbidden / Discord code 50007: Cannot send messages to this user), "
        "bob (500 Internal Server Error / no Discord code)" in caplog.messages
    )


@pytest.mark.parametrize(
    ("error", "expected_details"),
    [
        pytest.param(
            make_discord_api_error(500, "Internal Server Error", None, None),
            "500 Internal Server Error / no Discord code",
            id="http_error",
        ),
        pytest.param(
            DiscordNetworkError(
                method="POST",
                path="/api/v10/channels/2101/messages",
                reason="TimeoutError: timed out",
            ),
            "no response: TimeoutError: timed out",
            id="no_response",
        ),
    ],
)
def test_send_reminders_continues_after_unexpected_dm_errors(
    error: Exception,
    expected_details: str,
    fake_discord: FakeDiscord,
    caplog: pytest.LogCaptureFixture,
) -> None:
    fake_discord.post_message_errors = {ChannelId("2101"): error}
    caplog.set_level(logging.INFO, logger="jobs")

    run_send_reminders(POLL_EXPIRES_AT - timedelta(days=1))

    # The failed DM doesn't stop the loop, and one reply in the vote channel covers it.
    assert [channel_id for channel_id, _ in fake_discord.posted_messages] == [
        "2102",
        "2001",
        "2000",
    ]
    [failure_record] = [
        record
        for record in caplog.records
        if record.getMessage()
        == "Vote 3000 (11/30-12/6): failed to send a reminder DM to Alice"
    ]
    # Unlike closed DMs, these aren't the member's choice, so they're logged with
    # a traceback; logger.exception keeps it, so the cause can be found in the logs.
    assert failure_record.exc_info is not None
    assert (
        "Vote 3000 (11/30-12/6): sent 1/2 reminder DMs; sent to: bob; "
        f"not sent to: Alice ({expected_details})" in caplog.messages
    )
    assert (
        "Vote 3000 (11/30-12/6): posted a reminder in the vote channel"
        in caplog.messages
    )


def test_send_reminders_dms_master_the_summary_before_the_channel_reply(
    fake_discord: FakeDiscord, caplog: pytest.LogCaptureFixture
) -> None:
    fake_discord.post_message_errors = {
        ChannelId("2101"): make_discord_api_error(403, "Forbidden", 50007, None)
    }
    caplog.set_level(logging.INFO, logger="jobs")

    run_send_reminders(POLL_EXPIRES_AT - timedelta(days=1))

    # The report follows the reminder DMs and comes before the channel reply.
    assert fake_discord.calls[-3:] == [
        ("create_dm_channel", "4003"),
        ("post_message", "2001"),
        ("post_message", "2000"),
    ]
    # The master gets the same text as the summary log line.
    summary = (
        "Vote 3000 (11/30-12/6): sent 1/2 reminder DMs; sent to: bob; "
        "not sent to: Alice (403 Forbidden / Discord code 50007)"
    )
    assert fake_discord.posted_messages[1] == ("2001", {"content": summary})
    assert caplog.messages == [
        summary,
        "Vote 3000 (11/30-12/6): sent the reminder summary to the master",
        "Vote 3000 (11/30-12/6): posted a reminder in the vote channel",
    ]


@pytest.mark.parametrize(
    "error",
    [
        pytest.param(
            make_discord_api_error(500, "Internal Server Error", None, None),
            id="http_error",
        ),
        pytest.param(
            DiscordNetworkError(
                method="POST",
                path="/api/v10/channels/2001/messages",
                reason="TimeoutError: timed out",
            ),
            id="no_response",
        ),
    ],
)
def test_send_reminders_only_logs_when_the_summary_dm_to_master_fails(
    error: Exception, fake_discord: FakeDiscord, caplog: pytest.LogCaptureFixture
) -> None:
    fake_discord.post_message_errors = {ChannelId("2001"): error}
    caplog.set_level(logging.INFO, logger="jobs")

    # No exception: a failed report must not make Lambda retry and re-send reminders.
    run_send_reminders(POLL_EXPIRES_AT - timedelta(days=1))

    assert [channel_id for channel_id, _ in fake_discord.posted_messages] == [
        "2101",
        "2102",
    ]
    [failure_record] = [
        record
        for record in caplog.records
        if record.getMessage()
        == "Vote 3000 (11/30-12/6): failed to send the reminder summary to the master"
    ]
    assert failure_record.levelno == logging.ERROR
    assert failure_record.exc_info is not None
    assert (
        "Vote 3000 (11/30-12/6): sent the reminder summary to the master"
        not in caplog.messages
    )


def run_close_vote(now: datetime) -> None:
    close_vote("dummy-token", GuildId("1001"), ChannelId("2000"), UserId("4003"), now)


def test_close_vote_dms_master_then_marks_vote_then_locks_thread(
    fake_discord: FakeDiscord, caplog: pytest.LogCaptureFixture
) -> None:
    fake_discord.voters_by_answer_id = {AnswerId(1): [{"id": UserId("4001")}]}
    caplog.set_level(logging.INFO, logger="jobs")

    run_close_vote(POLL_EXPIRES_AT)

    assert fake_discord.calls == [
        ("get_channel_messages", "2000"),
        ("get_current_user",),
        ("get_answer_voters", "2000", "3000", 1),
        ("get_answer_voters", "2000", "3000", 2),
        ("list_guild_members", "1001"),
        ("create_dm_channel", "4003"),
        ("post_message", "2001"),
        ("add_reaction", "2000", "3000", "🏁"),
        ("modify_thread", "3000", True, False),
        ("modify_thread", "3000", True, True),
    ]
    assert fake_discord.posted_messages == [
        (
            "2001",
            {
                # Two humans: the bot member must not be counted.
                "content": "投票が締め切られたくぽ～\n"
                "1/2人が投票したくぽ。\n"
                "https://discord.com/channels/1001/3000\n"
                "\n"
                "以下のメンバーが未投票だったくぽ。\n"
                "<@4002>"
            },
        )
    ]
    assert caplog.messages == [
        "Vote 3000 (11/30-12/6): sent the deadline report to the master",
        "Vote 3000 (11/30-12/6): locked and archived the thread",
    ]


@pytest.mark.parametrize(
    ("emoji", "expected_log"),
    [
        pytest.param(
            "✅",
            "Vote 3000 (11/30-12/6): already sent the all-voted report; "
            "skipping the deadline report",
            id="all_voted_report_sent",
        ),
        # A retried run after the DM was sent but locking the thread failed.
        pytest.param(
            "🏁",
            "Vote 3000 (11/30-12/6): already sent the deadline report",
            id="deadline_report_sent",
        ),
    ],
)
def test_close_vote_skips_dm_but_still_locks_thread_when_master_got_a_report(
    emoji: str,
    expected_log: str,
    fake_discord: FakeDiscord,
    caplog: pytest.LogCaptureFixture,
) -> None:
    fake_discord.messages = [
        make_vote_message(reactions=[{"me": True, "emoji": {"name": emoji}}])
    ]
    caplog.set_level(logging.INFO, logger="jobs")

    run_close_vote(POLL_EXPIRES_AT)

    assert fake_discord.calls == [
        ("get_channel_messages", "2000"),
        ("get_current_user",),
        ("modify_thread", "3000", True, False),
        ("modify_thread", "3000", True, True),
    ]
    assert caplog.messages == [
        expected_log,
        "Vote 3000 (11/30-12/6): locked and archived the thread",
    ]


LOCK_AND_ARCHIVE_CALLS: list[Call] = [
    ("modify_thread", "3000", True, False),
    ("modify_thread", "3000", True, True),
]


@pytest.mark.parametrize(
    ("thread_locked", "thread_archived", "expected_modify_calls"),
    [
        pytest.param(False, False, LOCK_AND_ARCHIVE_CALLS, id="open"),
        pytest.param(True, False, LOCK_AND_ARCHIVE_CALLS, id="locked_only"),
        # One call with archived=True fails here (Discord code 50083).
        pytest.param(False, True, LOCK_AND_ARCHIVE_CALLS, id="archived_only"),
        pytest.param(True, True, [], id="locked_and_archived"),
    ],
)
def test_close_vote_locks_and_archives_thread_unless_already_done(
    thread_locked: bool,
    thread_archived: bool,
    expected_modify_calls: list[Call],
    fake_discord: FakeDiscord,
) -> None:
    # The DM step is skipped, so only the thread step is tested.
    fake_discord.messages = [
        make_vote_message(
            reactions=[{"me": True, "emoji": {"name": "🏁"}}],
            thread_locked=thread_locked,
            thread_archived=thread_archived,
        )
    ]

    run_close_vote(POLL_EXPIRES_AT)

    assert [
        call for call in fake_discord.calls if call[0] == "modify_thread"
    ] == expected_modify_calls


def test_close_vote_links_to_vote_message_without_thread(
    fake_discord: FakeDiscord, caplog: pytest.LogCaptureFixture
) -> None:
    fake_discord.messages = [make_vote_message(has_thread=False)]
    caplog.set_level(logging.INFO, logger="jobs")

    run_close_vote(POLL_EXPIRES_AT)

    assert len(fake_discord.posted_messages) == 1
    report_content = fake_discord.posted_messages[0][1]["content"]
    assert "https://discord.com/channels/1001/2000/3000" in report_content
    assert "modify_thread" not in fake_discord.call_names()
    assert caplog.messages == [
        "Vote 3000 (no thread): linking to the vote message instead of the thread",
        "Vote 3000 (no thread): sent the deadline report to the master",
    ]


def test_close_vote_does_nothing_before_poll_expiry(
    fake_discord: FakeDiscord, caplog: pytest.LogCaptureFixture
) -> None:
    run_close_vote(POLL_EXPIRES_AT - timedelta(seconds=1))

    assert fake_discord.call_names() == ["get_channel_messages", "get_current_user"]
    assert caplog.messages == [
        "Vote 3000 (11/30-12/6): the poll hasn't closed yet "
        "(closes at 2026-11-24 03:00:00+00:00)"
    ]


def test_close_vote_does_not_mark_vote_or_lock_thread_when_dm_fails(
    fake_discord: FakeDiscord,
) -> None:
    fake_discord.post_message_errors = {
        ChannelId("2001"): make_discord_api_error(
            500, "Internal Server Error", None, None
        )
    }

    with pytest.raises(DiscordApiError):
        run_close_vote(POLL_EXPIRES_AT)

    # Nothing is marked, so a retried run sends the DM again and then locks the thread.
    assert "add_reaction" not in fake_discord.call_names()
    assert "modify_thread" not in fake_discord.call_names()
