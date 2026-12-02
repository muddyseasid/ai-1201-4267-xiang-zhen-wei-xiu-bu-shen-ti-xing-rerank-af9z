from collections import Counter
from dataclasses import replace

from ..review_backfill import prefer_unreviewed
from ..schema import number
from .contracts import applicable


def duplicate_fraction(left, right):
    a, b = set(left), set(right)
    if not a or not b:
        return 0.
    return overlap(a, b)


def evaluate_spread(frame, policies):
    versions = applicable(frame, policies)
    if not versions:
        return
    quota = versions[0]
    settings = quota.values
    available = frame.ordered()
    counts = Counter()
    ordered = []
    while available and len(ordered) < frame.demand.limit:
        def contribution(item):
            repeated = max((duplicate_fraction(item.budget_facts.get('topics', ()),
                                                head.budget_facts.get('topics', ())) for head in ordered), default=0.)
            prominence = repeated * settings['strength'] if repeated >= settings['near'] else 0.
            penalty = prominence + counts[item.group] * settings['strength'] / 2
            return item.score - penalty, penalty

        remain = [item for item in available if counts[item.group] < settings['cap']]
        if not remain:
            break
        ranked = sorted(remain, key=lambda item: (-contribution(item)[0], item.ref))
        slots = frame.demand.limit - len(ordered)
        picked = prefer_unreviewed(ranked, lambda item: contribution(item)[0], frame.reviewed,
                                   frame.demand.at, slots)
        available.remove(picked)
        _, penalty = contribution(picked)
        ordered.append(picked.vote('township_mix', -quota.weight * penalty, rank_hint=len(ordered)))
        counts[picked.group] += 1
    for item in available:
        if counts[item.group] >= settings['cap']:
            frame.reject(item.ref, 'township_cap')
    for evaluated in ordered:
        frame.reminder_cards[evaluated.ref] = evaluated
    frame.filing_trace['diversified'] = len(ordered)


def overlap(a, b):
    return len(a & b) / min(len(a), len(b))

def check_branch_spread(record, minimum):
    measured = record.budget_facts.get('branch_spread')
    if measured is None:
        return None
    minimum = number(minimum, 'coverage_min', 0, 1_000_000)

    if measured < minimum:
        return None
    clearance = measured - minimum
    ratio = clearance / (3.0 + clearance)
    return 0.34 * ratio, {'units': '个', 'observed': measured,
                               'request': minimum, 'constraint': 'min'}



def check_hotspot_count(record, maximum):
    measured = record.budget_facts.get('hotspot_count')
    if measured is None:
        return None
    maximum = number(maximum, 'max_hotspots', 0, 1_000_000)

    if measured > maximum:
        return None
    clearance = maximum - measured
    ratio = clearance / (2.0 + clearance)
    return 0.28 * ratio, {'units': 'count', 'observed': measured,
                               'request': maximum, 'constraint': 'max'}



def check_reminder_load(record, maximum):
    measured = record.budget_facts.get('reminder_load')
    if measured is None:
        return None
    maximum = number(maximum, 'max_reminders', 0, 1_000_000)

    if measured > maximum:
        return None
    clearance = maximum - measured
    ratio = clearance / (4.0 + clearance)
    return 0.3 * ratio, {'units': 'count', 'observed': measured,
                               'request': maximum, 'constraint': 'max'}



def check_district_bound(record, target):
    measured = record.budget_facts.get('district_bound')
    if measured is None:
        return None
    target = number(target, 'requested_equity', 0, 1_000_000)

    gap = abs(measured - target)
    if gap > 23.0:
        return None
    ratio = 1 - gap / 23.0
    return 0.35 * ratio, {'units': 'percent', 'observed': measured,
                               'request': target, 'constraint': 'near'}


def operational_constraints(frame):
    checks = (
        ('coverage_min', check_branch_spread, 'branch_spread'),
        ('max_hotspots', check_hotspot_count, 'hotspot_count'),
        ('max_reminders', check_reminder_load, 'reminder_load'),
        ('requested_equity', check_district_bound, 'district_bound'),
    )
    filtered = [(field, evaluator, metric, frame.demand.budget_facts[field]) for field, evaluator, metric in checks
                if field in frame.demand.budget_facts]
    if not filtered:
        return
    for ref, entry in list(frame.reminder_cards.items()):
        explanations = dict(entry.budget_facts.get('criteria', {}))
        credibility = []
        for field, verify, metric, value in filtered:
            admissible = verify(entry, value)
            if admissible is None:
                frame.reject(ref, metric + '_constraint')
                break
            weight, proof = admissible
            explanations[field] = proof | {'field': metric, 'stage': 'township_balance'}
            credibility.append(weight)
        else:
            frame.reminder_cards[ref] = entry.vote('township_balance_measurements', sum(credibility), criteria=explanations)


def assess(frame, policies):
    operational_constraints(frame)
    evaluate_spread(frame, policies)
