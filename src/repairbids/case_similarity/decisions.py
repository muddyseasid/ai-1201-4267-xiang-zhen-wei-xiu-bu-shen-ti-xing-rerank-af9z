from ..schema import phrase, strings, text
from ..schema import number
from .contracts import applicable


def normalized_overlap(planned, present):
    wanted, listed = set(planned), set(present)
    if not wanted:
        return 0.
    shared = wanted & listed
    if not shared:
        return 0.
    return similarity(len(shared), len(wanted), len(listed))


def evaluate_affinity(frame, policies):
    settings = applicable(frame, policies)
    if not settings:
        return
    rule = settings[0]
    target = frame.demand.budget_facts.get('repair_scope', rule.values['tags'])
    tags = strings(target, 'repair_scope', lambda value, name: phrase(text(value, name)))
    for reference, candidate in list(frame.reminder_cards.items()):
        coverage = normalized_overlap(tags, candidate.budget_facts.get('topics', ()))
        if coverage < rule.values['minimum']:
            frame.reject(reference, 'repair_topic')
        else:
            frame.reminder_cards[reference] = candidate.vote('case_relevance', coverage * rule.values['boost'] * rule.weight,
                                                        overlap=round(coverage, 6))


def similarity(matches, wanted, listed):
    return matches / (wanted + listed - matches)

def check_neighbor_score(record, minimum):
    measured = record.budget_facts.get('neighbor_score')
    if measured is None:
        return None
    minimum = number(minimum, 'minimum_neighbor_score', 0, 1_000_000)

    if measured < minimum:
        return None
    clearance = measured - minimum
    ratio = clearance / (22.0 + clearance)
    return 0.33 * ratio, {'units': 'percent', 'observed': measured,
                               'request': minimum, 'constraint': 'min'}



def check_repair_card_length(record, target):
    measured = record.budget_facts.get('repair_card_length')
    if measured is None:
        return None
    target = number(target, 'target_card_length', 0, 1_000_000)

    gap = abs(measured - target)
    if gap > 11.0:
        return None
    ratio = 1 - gap / 11.0
    return 0.3 * ratio, {'units': '行', 'observed': measured,
                               'request': target, 'constraint': 'near'}



def check_repeat_reports(record, maximum):
    measured = record.budget_facts.get('repeat_reports')
    if measured is None:
        return None
    maximum = number(maximum, 'max_report_repeats', 0, 1_000_000)

    if measured > maximum:
        return None
    clearance = maximum - measured
    ratio = clearance / (3.0 + clearance)
    return 0.27 * ratio, {'units': 'count', 'observed': measured,
                               'request': maximum, 'constraint': 'max'}



def check_hazard_grade(record, minimum):
    measured = record.budget_facts.get('hazard_grade')
    if measured is None:
        return None
    minimum = number(minimum, 'minimum_hazard_grade', 0, 1_000_000)

    if measured < minimum:
        return None
    clearance = measured - minimum
    ratio = clearance / (3.0 + clearance)
    return 0.34 * ratio, {'units': 'grade', 'observed': measured,
                               'request': minimum, 'constraint': 'min'}


def operational_constraints(frame):
    checks = (
        ('minimum_neighbor_score', check_neighbor_score, 'neighbor_score'),
        ('target_card_length', check_repair_card_length, 'repair_card_length'),
        ('max_report_repeats', check_repeat_reports, 'repeat_reports'),
        ('minimum_hazard_grade', check_hazard_grade, 'hazard_grade'),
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
            explanations[field] = proof | {'field': metric, 'stage': 'case_similarity'}
            credibility.append(weight)
        else:
            frame.reminder_cards[ref] = entry.vote('case_similarity_measurements', sum(credibility), criteria=explanations)


def assess(frame, policies):
    operational_constraints(frame)
    evaluate_affinity(frame, policies)
