import logging
from datetime import date, datetime
from typing import NamedTuple

from discord_api import (
    CANNOT_SEND_MESSAGES_TO_USER,
    CANNOT_SEND_MESSAGES_TO_USER_NO_MUTUAL_GUILDS,
    ChannelId,
    DiscordApiError,
    DiscordNetworkError,
    GuildId,
    GuildMember,
    Message,
    MessageCreateRequest,
    MessageId,
    PollResponse,
    UserId,
    add_reaction,
    create_dm_channel,
    get_answer_voters,
    get_channel_messages,
    get_current_user,
    get_thread_id_started_from,
    list_guild_members,
    modify_thread,
    post_message,
    start_thread_from_message,
)
from schedule import format_date_range, get_week_after_nearest_monday, remove_break_days
from vote import (
    ALL_VOTED_REPORTED_EMOJI,
    COMMENT_THREAD_AUTO_ARCHIVE_MINUTES,
    COMMENT_THREAD_NAME_SUFFIX,
    DEADLINE_REPORTED_EMOJI,
    build_all_voted_report_message,
    build_deadline_report_message,
    build_dm_reminder_message,
    build_vote_channel_reminder_message,
    build_vote_message,
    collect_voter_ids,
    find_latest_vote_message,
    format_comment_thread_name,
    format_message_url,
    format_thread_url,
    get_display_name,
    has_own_reaction,
    is_vote_for,
    parse_poll_expiry,
    summarize_vote,
)

logger = logging.getLogger(__name__)


class _Vote(NamedTuple):
    message: Message
    poll: PollResponse
    log_prefix: str
    expires_at: datetime


def _format_vote_log_prefix(vote_message_id: MessageId, vote_label: str) -> str:
    return f"Vote {vote_message_id} ({vote_label}):"


def _format_vote_label(vote_message: Message) -> str:
    thread = vote_message.get("thread")
    thread_name = thread["name"] if thread is not None else "no thread"
    return thread_name.removesuffix(COMMENT_THREAD_NAME_SUFFIX).rstrip()


def _fetch_latest_vote(token: str, channel_id: ChannelId) -> _Vote | None:
    """Fetch the newest vote in the channel, or log a warning and return None."""
    channel_messages = get_channel_messages(token, channel_id)
    bot_id = get_current_user(token)["id"]
    vote_message = find_latest_vote_message(channel_messages, bot_id)
    if vote_message is None:
        logger.warning("No vote message found in channel %s", channel_id)
        return None
    log_prefix = _format_vote_log_prefix(
        vote_message["id"], _format_vote_label(vote_message)
    )
    if "poll" not in vote_message:
        logger.warning("%s the message has no poll", log_prefix)
        return None
    poll = vote_message["poll"]
    return _Vote(
        message=vote_message,
        poll=poll,
        log_prefix=log_prefix,
        expires_at=parse_poll_expiry(poll),
    )


def _fetch_voter_ids(
    token: str, channel_id: ChannelId, vote_message_id: MessageId, poll: PollResponse
) -> set[UserId]:
    poll_answer_ids = [answer["answer_id"] for answer in poll["answers"]]
    voters_per_answer = [
        get_answer_voters(token, channel_id, vote_message_id, poll_answer_id)
        for poll_answer_id in poll_answer_ids
    ]
    return collect_voter_ids(voters_per_answer)


def _send_dm(token: str, recipient_id: UserId, body: MessageCreateRequest) -> None:
    dm_channel = create_dm_channel(token, recipient_id)
    post_message(token, dm_channel["id"], body)


def _choose_report_url(
    guild_id: GuildId, channel_id: ChannelId, vote_message: Message, log_prefix: str
) -> str:
    if "thread" in vote_message:
        return format_thread_url(
            guild_id, get_thread_id_started_from(vote_message["id"])
        )
    logger.warning("%s linking to the vote message instead of the thread", log_prefix)
    return format_message_url(guild_id, channel_id, vote_message["id"])


def start_vote(
    token: str,
    channel_id: ChannelId,
    today: date,
    break_periods: list[tuple[date, date]],
) -> None:
    """Post this week's vote and start its comment thread.

    Days in a break period are left out of the candidates; if every day is a
    break, nothing is posted.

    If an earlier run already posted this week's vote, reuse it and only
    start the thread if it's missing, so a retried run never posts twice.
    """
    week_days = get_week_after_nearest_monday(today)
    candidate_days = remove_break_days(week_days, break_periods)
    if not candidate_days:
        week_range = format_date_range(week_days[0], week_days[-1])
        logger.info("Week %s: every day is a break; no vote posted", week_range)
        return

    date_range = format_date_range(candidate_days[0], candidate_days[-1])
    channel_messages = get_channel_messages(token, channel_id)
    bot_id = get_current_user(token)["id"]
    latest_vote_message = find_latest_vote_message(channel_messages, bot_id)

    if latest_vote_message is not None and is_vote_for(
        latest_vote_message, candidate_days
    ):
        vote_message = latest_vote_message
        log_prefix = _format_vote_log_prefix(vote_message["id"], date_range)
        logger.info("%s already posted; reusing it", log_prefix)
    else:
        vote_message = post_message(
            token, channel_id, build_vote_message(candidate_days)
        )
        log_prefix = _format_vote_log_prefix(vote_message["id"], date_range)
        logger.info("%s posted", log_prefix)

    if "thread" in vote_message:
        logger.info("%s already has a thread", log_prefix)
    else:
        thread_name = format_comment_thread_name(candidate_days)
        start_thread_from_message(
            token,
            channel_id,
            vote_message["id"],
            thread_name,
            COMMENT_THREAD_AUTO_ARCHIVE_MINUTES,
        )
        logger.info("%s started thread '%s'", log_prefix, thread_name)


def report_if_all_voted(
    token: str,
    guild_id: GuildId,
    channel_id: ChannelId,
    master_user_id: UserId,
    now: datetime,
) -> None:
    """DM the master once when every human member has voted on the open vote.

    Marks the vote message with ALL_VOTED_REPORTED_EMOJI after the DM is sent.
    `now` must be timezone-aware.
    """
    vote = _fetch_latest_vote(token, channel_id)
    if vote is None:
        return
    vote_message, poll, log_prefix, poll_expires_at = vote
    vote_message_id = vote_message["id"]
    if now >= poll_expires_at:
        logger.debug("%s the poll has already closed", log_prefix)
        return
    if has_own_reaction(vote_message, ALL_VOTED_REPORTED_EMOJI):
        logger.debug("%s already sent the all-voted report", log_prefix)
        return

    voter_ids = _fetch_voter_ids(token, channel_id, vote_message_id, poll)
    guild_members = list_guild_members(token, guild_id)

    human_member_count, human_non_voters = summarize_vote(guild_members, voter_ids)
    voted_count = human_member_count - len(human_non_voters)

    logger.info(
        "%s %d/%d members have voted",
        log_prefix,
        voted_count,
        human_member_count,
    )

    if human_non_voters:
        return

    url = _choose_report_url(guild_id, channel_id, vote_message, log_prefix)
    all_voted_report_message = build_all_voted_report_message(
        human_member_count,
        url,
        poll_expires_at,
    )
    _send_dm(token, master_user_id, all_voted_report_message)
    logger.info("%s sent the all-voted report to the master", log_prefix)
    add_reaction(token, channel_id, vote_message_id, ALL_VOTED_REPORTED_EMOJI)


def send_reminders(
    token: str,
    guild_id: GuildId,
    channel_id: ChannelId,
    master_user_id: UserId,
    now: datetime,
) -> None:
    """DM a reminder to every human member who hasn't voted.

    Then DM the master a summary of who got a reminder; a failure there is
    only logged, so a retry never re-sends the reminders. If any reminder
    DM can't be delivered (DMs closed or another error), post one reminder
    in the vote channel as well.
    `now` must be timezone-aware.
    """
    vote = _fetch_latest_vote(token, channel_id)
    if vote is None:
        return
    vote_message, poll, log_prefix, poll_expires_at = vote
    vote_message_id = vote_message["id"]
    if now >= poll_expires_at:
        logger.warning("%s the poll has already closed; no reminders sent", log_prefix)
        return

    voter_ids = _fetch_voter_ids(token, channel_id, vote_message_id, poll)
    guild_members = list_guild_members(token, guild_id)

    human_non_voters = summarize_vote(guild_members, voter_ids).human_non_voters
    if not human_non_voters:
        logger.info("%s everyone has voted; no reminders needed", log_prefix)
        return

    dm_sent_members: list[GuildMember] = []
    dm_failures: list[tuple[GuildMember, DiscordApiError | DiscordNetworkError]] = []
    dm_reminder_message = build_dm_reminder_message(
        format_message_url(guild_id, channel_id, vote_message_id), poll_expires_at
    )

    for human_non_voter in human_non_voters:
        try:
            _send_dm(token, human_non_voter["user"]["id"], dm_reminder_message)
        except (DiscordApiError, DiscordNetworkError) as error:
            dm_failures.append((human_non_voter, error))
            closed_dm = isinstance(error, DiscordApiError) and error.discord_code in (
                CANNOT_SEND_MESSAGES_TO_USER,
                CANNOT_SEND_MESSAGES_TO_USER_NO_MUTUAL_GUILDS,
            )
            # Closed DMs are the member's choice; any other error is a problem.
            if not closed_dm:
                logger.exception(
                    "%s failed to send a reminder DM to %s",
                    log_prefix,
                    get_display_name(human_non_voter),
                )
        else:
            dm_sent_members.append(human_non_voter)

    member_parts: list[str] = []
    if dm_sent_members:
        sent_names = ", ".join(
            get_display_name(dm_sent_member) for dm_sent_member in dm_sent_members
        )
        member_parts.append(f"sent to: {sent_names}")
    if dm_failures:
        failures = ", ".join(
            f"{get_display_name(member)} ({error.format_details()})"
            for member, error in dm_failures
        )
        member_parts.append(f"not sent to: {failures}")

    reminder_summary = (
        f"{log_prefix} sent {len(dm_sent_members)}/{len(human_non_voters)} "
        f"reminder DMs; {'; '.join(member_parts)}"
    )
    logger.info("%s", reminder_summary)
    try:
        _send_dm(token, master_user_id, MessageCreateRequest(content=reminder_summary))
    except DiscordApiError, DiscordNetworkError:
        logger.exception(
            "%s failed to send the reminder summary to the master", log_prefix
        )
    else:
        logger.info("%s sent the reminder summary to the master", log_prefix)

    if dm_failures:
        vote_channel_reminder_message = build_vote_channel_reminder_message(
            vote_message_id, poll_expires_at
        )
        post_message(token, channel_id, vote_channel_reminder_message)
        logger.info("%s posted a reminder in the vote channel", log_prefix)


def _send_deadline_report(
    token: str,
    *,
    guild_id: GuildId,
    channel_id: ChannelId,
    master_user_id: UserId,
    vote_message: Message,
    poll: PollResponse,
    log_prefix: str,
) -> None:
    if has_own_reaction(vote_message, DEADLINE_REPORTED_EMOJI):
        logger.info("%s already sent the deadline report", log_prefix)
    elif has_own_reaction(vote_message, ALL_VOTED_REPORTED_EMOJI):
        logger.info(
            "%s already sent the all-voted report; skipping the deadline report",
            log_prefix,
        )
    else:
        vote_message_id = vote_message["id"]
        voter_ids = _fetch_voter_ids(token, channel_id, vote_message_id, poll)
        guild_members = list_guild_members(token, guild_id)
        human_member_count, human_non_voters = summarize_vote(guild_members, voter_ids)
        url = _choose_report_url(guild_id, channel_id, vote_message, log_prefix)
        deadline_report_message = build_deadline_report_message(
            human_member_count, human_non_voters, url
        )

        _send_dm(token, master_user_id, deadline_report_message)
        logger.info("%s sent the deadline report to the master", log_prefix)
        add_reaction(token, channel_id, vote_message_id, DEADLINE_REPORTED_EMOJI)


def _lock_and_archive_thread(
    token: str, vote_message: Message, log_prefix: str
) -> None:
    if "thread" not in vote_message:
        return
    thread_metadata = vote_message["thread"]["thread_metadata"]
    if thread_metadata["locked"] and thread_metadata["archived"]:
        logger.info("%s the thread is already locked and archived", log_prefix)
    else:
        thread_id = get_thread_id_started_from(vote_message["id"])
        # An archived thread can't be locked while it stays archived
        # (400, Discord code 50083), so unarchive it while locking, then archive it.
        # Seen on the test server: this works from every locked/archived state.
        modify_thread(token, thread_id, locked=True, archived=False)
        modify_thread(token, thread_id, locked=True, archived=True)
        logger.info("%s locked and archived the thread", log_prefix)


def close_vote(
    token: str,
    guild_id: GuildId,
    channel_id: ChannelId,
    master_user_id: UserId,
    now: datetime,
) -> None:
    """Report the closed vote to the master and lock its comment thread.

    Skips the DM if the master already got a report (✅ or 🏁), and skips
    the thread step if the thread is already locked and archived, so a
    retried run doesn't repeat finished steps.
    `now` must be timezone-aware.
    """
    vote = _fetch_latest_vote(token, channel_id)
    if vote is None:
        return
    vote_message, poll, log_prefix, poll_expires_at = vote
    if now < poll_expires_at:
        logger.warning(
            "%s the poll hasn't closed yet (closes at %s)", log_prefix, poll_expires_at
        )
        return
    _send_deadline_report(
        token,
        guild_id=guild_id,
        channel_id=channel_id,
        master_user_id=master_user_id,
        vote_message=vote_message,
        poll=poll,
        log_prefix=log_prefix,
    )
    _lock_and_archive_thread(token, vote_message, log_prefix)
