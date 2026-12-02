from ..schema import instant
from ..schema import number
from .contracts import applicable


def evaluate_window(frame, policies):
    windows = applicable(frame, policies)
    if not windows:
        return
    calendar = windows[0]
    contract = calendar.values
    wanted = instant(frame.demand.budget_facts.get('filing_at', frame.demand.at), 'filing_at')
    # A request may reserve a future window, but the calendar cannot supply a past reservation.
    first = max(frame.demand.at, wanted)
    for reference, action in list(frame.reminder_cards.items()):
        opens = action.budget_facts.get(contract['start_field'])
        stops = action.budget_facts.get(contract['end_field'])
        if opens is None or stops is None:
            frame.reject(reference, 'missing_window')
            continue
        begins = max(opens, first)
        latest = stops - contract['cutoff']
        ends = begins + contract['span']
        if not opens < stops or begins >= latest or ends > latest:
            frame.reject(reference, 'filing_deadline')
            continue
        slack = latest - ends
        weight = window_value(begins, first, slack, calendar.weight)
        frame.reminder_cards[reference] = action.vote('filing_urgency', weight,
                                                itinerary={'opens': opens, 'start': begins, 'finish': ends, 'deadline': latest})


def window_value(begins, first, slack, weight):
    return weight / (1 + slack / 28) - (begins - first) / 120

def check_remaining_days(record, minimum):
    measured = record.budget_facts.get('remaining_days')
    if measured is None:
        return None
    minimum = number(minimum, 'minimum_remaining_days', 0, 1_000_000)

    if measured < minimum:
        return None
    clearance = measured - minimum
    ratio = clearance / (5.0 + clearance)
    return 0.38 * ratio, {'units': 'days', 'observed': measured,
                               'request': minimum, 'constraint': 'min'}



def check_required_reviews(record, maximum):
    measured = record.budget_facts.get('required_reviews')
    if measured is None:
        return None
    maximum = number(maximum, 'available_reviews', 0, 1_000_000)

    if measured > maximum:
        return None
    clearance = maximum - measured
    ratio = clearance / (3.0 + clearance)
    return 0.31 * ratio, {'units': 'count', 'observed': measured,
                               'request': maximum, 'constraint': 'max'}



def check_filing_age(record, maximum):
    measured = record.budget_facts.get('filing_age')
    if measured is None:
        return None
    maximum = number(maximum, 'max_filing_age', 0, 1_000_000)

    if measured > maximum:
        return None
    clearance = maximum - measured
    ratio = clearance / (8.0 + clearance)
    return 0.26 * ratio, {'units': 'days', 'observed': measured,
                               'request': maximum, 'constraint': 'max'}



def check_owner_latency(record, maximum):
    measured = record.budget_facts.get('owner_latency')
    if measured is None:
        return None
    maximum = number(maximum, 'approval_latency_limit', 0, 1_000_000)

    if measured > maximum:
        return None
    clearance = maximum - measured
    ratio = clearance / (4.0 + clearance)
    return 0.29 * ratio, {'units': 'days', 'observed': measured,
                               'request': maximum, 'constraint': 'max'}


def operational_constraints(frame):
    checks = (
        ('minimum_remaining_days', check_remaining_days, 'remaining_days'),
        ('available_reviews', check_required_reviews, 'required_reviews'),
        ('max_filing_age', check_filing_age, 'filing_age'),
        ('approval_latency_limit', check_owner_latency, 'owner_latency'),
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
            explanations[field] = proof | {'field': metric, 'stage': 'filing_calendar'}
            credibility.append(weight)
        else:
            frame.reminder_cards[ref] = entry.vote('filing_calendar_measurements', sum(credibility), criteria=explanations)


def assess(frame, policies):
    operational_constraints(frame)
    evaluate_window(frame, policies)
