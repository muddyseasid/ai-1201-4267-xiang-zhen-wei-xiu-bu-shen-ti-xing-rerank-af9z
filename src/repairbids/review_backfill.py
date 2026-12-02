"""已核对材料、尚未送审的补申卡：回填状态如何进入首屏排序。

联络员把「材料已核对、尚未送审」的卡回填后，下一次查询仍要把它计入排序。
已核对卡继续反复出现在首屏会挤掉新的相关事项；但临到截止的卡如果被一律
降级，又容易掉出首屏而误期。因此回填只作为近似同分时的次序规则：
两卡的检索相关性与剩余申报时间都相近时，未核对卡优先入选；时间差得较远
（尤其是已核对卡明显更临期）时，仍按原有先后。
"""

from .schema import checksum

RELEVANCE_TOLERANCE = 0.25
DEADLINE_TOLERANCE = 90


def card_digest(row):
    """Content fingerprint of a stored card.

    Replacing a card with an amended version (补齐材料并改版) changes this digest,
    so a backfill recorded against the old version can no longer match.
    """
    return checksum(row)


def deadline(entry):
    return entry.budget_facts.get('itinerary', {}).get('deadline')


def remaining_seconds(entry, at):
    when = deadline(entry)
    return None if when is None else when - at


def near_tie(left_relevance, right_relevance, left_remaining, right_remaining):
    """Whether two cards are close enough on both relevance and remaining time."""
    if left_remaining is None or right_remaining is None:
        return False
    return (abs(left_relevance - right_relevance) <= RELEVANCE_TOLERANCE
            and abs(left_remaining - right_remaining) <= DEADLINE_TOLERANCE)


def prefer_unreviewed(ordered, relevance, reviewed, at, slots=None):
    """Pick from cards already sorted by the caller's usual priority.

    The rule only bites while the first screen is down to its last slot: a
    reviewed card sitting at the top is passed over for the first unreviewed
    card that is a near tie on relevance and remaining filing time. Otherwise,
    including when an unreviewed card is already on top or when the reviewed
    card is clearly more urgent, the usual leader is returned unchanged.
    """
    if not ordered:
        return None
    top = ordered[0]
    remaining_slots = len(ordered) if slots is None else slots
    if remaining_slots != 1 or top.ref not in reviewed:
        return top
    leading = relevance(top)
    leading_left = remaining_seconds(top, at)
    for rival in ordered[1:]:
        if rival.ref in reviewed:
            continue
        if near_tie(leading, relevance(rival), leading_left, remaining_seconds(rival, at)):
            return rival
    return top
