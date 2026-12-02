from ..schema import phrase, strings, text
from ..schema import number
from .contracts import applicable


def evaluate_eligibility(frame, policies):
    settings = applicable(frame, policies)
    if not settings:
        return
    reminders = settings[0]
    for reference, entry in list(frame.reminder_cards.items()):
        offered = set(reminders.values['offers'])
        defaults = reminders.values['requires']
        requested = frame.demand.budget_facts.get('budget_class', defaults)
        if isinstance(requested, str):
            requested = (requested,)
        needed = set(strings(requested, 'budget_class', lambda value, name: phrase(text(value, name))))
        supported = set(entry.budget_facts.get('programs', ())) & offered
        absent = sorted(needed - supported)
        if absent:
            if supported or not reminders.values['unknown']:
                frame.reject(reference, 'ineligible_fund')
                continue
            frame.filing_exceptions['unverified_capability'] += 1
        points = len(needed & supported) / max(1, len(needed))
        frame.reminder_cards[reference] = entry.vote('budget_eligibility', points * reminders.weight,
                                              eligibility=sorted(needed & supported))




def check_pool_headroom(record, minimum):
    measured = record.budget_facts.get('pool_headroom')
    if measured is None:
        return None
    minimum = number(minimum, 'minimum_pool', 0, 1_000_000)

    if measured < minimum:
        return None
    clearance = measured - minimum
    ratio = clearance / (5.0 + clearance)
    return 0.35 * ratio, {'units': '千元', 'observed': measured,
                               'request': minimum, 'constraint': 'min'}



def check_subsidy_match(record, minimum):
    measured = record.budget_facts.get('subsidy_match')
    if measured is None:
        return None
    minimum = number(minimum, 'subsidy_min', 0, 1_000_000)

    if measured < minimum:
        return None
    clearance = measured - minimum
    ratio = clearance / (15.0 + clearance)
    return 0.32 * ratio, {'units': 'percent', 'observed': measured,
                               'request': minimum, 'constraint': 'min'}



def check_private_funding(record, maximum):
    measured = record.budget_facts.get('private_funding')
    if measured is None:
        return None
    maximum = number(maximum, 'private_share_cap', 0, 1_000_000)

    if measured > maximum:
        return None
    clearance = maximum - measured
    ratio = clearance / (10.0 + clearance)
    return 0.26 * ratio, {'units': 'percent', 'observed': measured,
                               'request': maximum, 'constraint': 'max'}



def check_annual_reserve(record, minimum):
    measured = record.budget_facts.get('annual_reserve')
    if measured is None:
        return None
    minimum = number(minimum, 'min_annual_reserve', 0, 1_000_000)

    if measured < minimum:
        return None
    clearance = measured - minimum
    ratio = clearance / (5.0 + clearance)
    return 0.29 * ratio, {'units': '千元', 'observed': measured,
                               'request': minimum, 'constraint': 'min'}


def operational_constraints(frame):
    checks = (
        ('minimum_pool', check_pool_headroom, 'pool_headroom'),
        ('subsidy_min', check_subsidy_match, 'subsidy_match'),
        ('private_share_cap', check_private_funding, 'private_funding'),
        ('min_annual_reserve', check_annual_reserve, 'annual_reserve'),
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
            explanations[field] = proof | {'field': metric, 'stage': 'eligibility_signals'}
            credibility.append(weight)
        else:
            frame.reminder_cards[ref] = entry.vote('eligibility_signals_measurements', sum(credibility), criteria=explanations)


def assess(frame, policies):
    operational_constraints(frame)
    evaluate_eligibility(frame, policies)
