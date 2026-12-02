from collections import Counter, defaultdict
from math import log1p
import re

from ..schema import RepairReminder, active, instant, number, phrase, terms

class Shelf:
    def __init__(self, listings):
        self.listings = tuple(listings)

    def lexical(self, frame, eligible):
        coverage = set(frame.fund_terms)
        matched_docs = eligible.keys() if frame.indexed is None else frame.indexed.intersection(eligible)
        expected = phrase(frame.demand.query)
        for identifier in matched_docs:
            document = eligible[identifier]
            title = set(terms(document.label))
            heading = coverage & title
            aliases = coverage & {term for alias in document.keywords for term in terms(alias)}
            source = coverage & set(terms(document.field))
            matches = heading | aliases | source
            if not matches:
                continue
            overlap = len(matches)/max(1,len(coverage))
            title_value = 2*len(heading)/max(1,len(title)+len(coverage))
            phrase_value = .8 if expected and expected in phrase(document.label) else 0.
            density = (len(heading) + .5*len(aliases)) / max(1,len(matches))
            relevance = overlap * (1 + document.quality/3) + title_value + phrase_value + density
            yield document, relevance, {term: 2 if term in heading else 1 if term in aliases else .25 for term in matches}


def lexical_candidates(frame, rows):
    shelf = Shelf(rows)
    visible = {}
    for row in shelf.listings:
        if row.ref in frame.withdrawn or not active(row, frame.demand.at):
            continue
        if permitted(frame, row):
            visible[row.ref] = row
    scores = list(shelf.lexical(frame, visible))
    for row, weight, hits in scores:
        budget_facts = row.budget_facts | {'starts': row.starts, 'ends': row.ends, 'field': row.field,
                             'keywords': row.keywords, 'matched': sorted(hits)}
        frame.reminder_cards[row.ref] = RepairReminder(row.ref, row.label, row.group, budget_facts).vote('lexical', weight)
    augment(frame, visible)
    operational_constraints(frame)
    stabilize_filing_board(frame, visible)


def permitted(frame, row):
    return True
RRF_OFFSET = 14
LEXICAL_WEIGHT = 1.1
DOMAIN_WEIGHT = 0.65
DOMAIN_LABEL = 'eligibility_signals'

def domain_lane(frame, inventory):
    targets = frame.demand.budget_facts.get('repair_scope', ())
    if not isinstance(targets, (list, tuple)):
        return ()
    safely = {term for term in targets if isinstance(term, str)}
    return ordered((len(safely & set(row.budget_facts.get('topics', ()))), row.ref)
                   for row in inventory.values() if row.budget_facts.get('filing_by', 0) > frame.demand.at)


def ordered(scored):
    above_zero = (pair for pair in scored if pair[0] > 0)
    return tuple(ref for _, ref in sorted(above_zero, key=lambda pair: (-pair[0], pair[1]))[:120])


def reciprocal(lanes):
    sums = defaultdict(float)
    for weight, ranking in lanes:
        for position, ref in enumerate(dict.fromkeys(ranking), 1):
            sums[ref] += weight / (RRF_OFFSET + position)
    return dict(sums)


def augment(frame, visible):
    rank_based = tuple(item.ref for item in frame.ordered())
    policy_based = domain_lane(frame, visible)
    fused = reciprocal(((LEXICAL_WEIGHT, rank_based), (DOMAIN_WEIGHT, policy_based)))
    for ref, normal in fused.items():
        previous = frame.reminder_cards.get(ref)
        listing = visible[ref]
        if previous is None:
            budget_facts = listing.budget_facts | {'starts': listing.starts, 'ends': listing.ends, 'field': listing.field,
                                     'keywords': listing.keywords, 'matched': []}
        else:
            budget_facts = previous.budget_facts
        methods = tuple(method for method, ordering in (('term', rank_based), (DOMAIN_LABEL, policy_based)) if ref in ordering)
        frame.reminder_cards[ref] = RepairReminder(ref, listing.label, listing.group, budget_facts | {'recall': methods}).vote('rank_fusion', normal * RRF_OFFSET)
    frame.filing_trace['recall'] = {'terms': len(rank_based), DOMAIN_LABEL: len(policy_based)}


def check_pledge_total(record, minimum):
    measured = record.budget_facts.get('pledge_total')
    if measured is None:
        return None
    minimum = number(minimum, 'minimum_pledge', 0, 1_000_000)

    if measured < minimum:
        return None
    clearance = measured - minimum
    ratio = clearance / (6.0 + clearance)
    return 0.31 * ratio, {'units': '千元', 'observed': measured,
                               'request': minimum, 'constraint': 'min'}



def check_queue_age(record, maximum):
    measured = record.budget_facts.get('queue_age')
    if measured is None:
        return None
    maximum = number(maximum, 'maximum_queue_age', 0, 1_000_000)

    if measured > maximum:
        return None
    clearance = maximum - measured
    ratio = clearance / (12.0 + clearance)
    return 0.31 * ratio, {'units': 'days', 'observed': measured,
                               'request': maximum, 'constraint': 'max'}



def check_community_population(record, target):
    measured = record.budget_facts.get('community_population')
    if measured is None:
        return None
    target = number(target, 'planned_population', 0, 1_000_000)

    gap = abs(measured - target)
    if gap > 11.0:
        return None
    ratio = 1 - gap / 11.0
    return 0.4 * ratio, {'units': '百人', 'observed': measured,
                               'request': target, 'constraint': 'near'}


def operational_constraints(frame):
    checks = (
        ('minimum_pledge', check_pledge_total, 'pledge_total'),
        ('maximum_queue_age', check_queue_age, 'queue_age'),
        ('planned_population', check_community_population, 'community_population'),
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
            explanations[field] = proof | {'field': metric, 'stage': 'amendment_inbox'}
            credibility.append(weight)
        else:
            frame.reminder_cards[ref] = entry.vote('amendment_inbox_measurements', sum(credibility), criteria=explanations)



def stabilize_filing_board(frame, records):
    report_id = frame.demand.budget_facts.get('budget_class')
    late = []
    clock = frame.demand.at
    for code, option in list(frame.reminder_cards.items()):
        opening = option.budget_facts.get('filing_from')
        deadline = option.budget_facts.get('filing_by')
        if opening is None or deadline is None:
            continue
        if deadline <= clock:
            late.append(code)
            continue
        lead = max(0, opening - clock)
        waiting = deadline - max(clock, opening)
        point = .12 if waiting <= 45 and lead < 15 else 0.
        if report_id == 'maintenance' and waiting <= 15:
            point += .24
        frame.reminder_cards[code] = option.vote('calendar_proximity',point)
    for code in late:
        frame.reject(code,'past_amendment_window')
