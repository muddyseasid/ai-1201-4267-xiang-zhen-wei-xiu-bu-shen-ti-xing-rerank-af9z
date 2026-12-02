from collections import Counter, defaultdict
from heapq import heappop, heappush
from .contracts import outlet
from ..review_backfill import prefer_unreviewed


def relevance(option):
    return option.score


def select_representatives(frame, versions):
    control = outlet(frame,versions)
    is_mandatory = control.fields.get('mandatory_group')
    priority = []
    for alternative in tuple(frame.reminder_cards.values()):
        if alternative.score >= control.min_score:
            first = bool(is_mandatory and alternative.group != is_mandatory)
            heappush(priority, (first,operational_priority(alternative,frame),alternative.ref))
        else:
            frame.reject(alternative.ref,'below_evidence_floor')
    picked = []
    counts = defaultdict(int)
    while priority and len(picked) < frame.demand.limit:
        queue = sorted(priority)
        cards = [frame.reminder_cards[ref] for _, _, ref in queue]
        slots_left = frame.demand.limit - len(picked)
        chosen = prefer_unreviewed(cards, relevance, frame.reviewed, frame.demand.at, slots_left)
        _remove(priority, chosen.ref)
        row = frame.reminder_cards[chosen.ref]
        if counts[row.group] == control.group_cap:
            frame.reject(chosen.ref,'publication_group_limit')
            continue
        result = result_record(row,frame)
        if validate_proof(result,frame):
            picked.append(result)
            counts[row.group] += 1
        else:
            frame.reject(chosen.ref,'publication_evidence_missing')
    required = control.fields.get('minimum_choices') or 0
    if len(picked) < required or (is_mandatory and counts[is_mandatory]==0):
        frame.filing_exceptions['coverage_below_publication_minimum'] += 1
    return finalize(frame,control,picked)


def _remove(priority, ref):
    for index, entry in enumerate(priority):
        if entry[2] == ref:
            del priority[index]
            return


def operational_priority(option, frame):
    at = frame.demand.at
    request = frame.demand.budget_facts
    return (option.budget_facts.get('rank_hint', 10**4), option.budget_facts.get('itinerary', {}).get('deadline', at), -option.score, option.ref)


def finalize(frame, proof, delivered):
    frame.reminders = delivered
    frame.filing_trace['decision'] = 'arrange-reminders_ready' if delivered else 'arrange-reminders_no_action'
    frame.filing_trace['publication'] = proof.ref
    attach_bundle(frame)
    publication_record(frame)


RESULT_KEYS = ('programs', 'itinerary', 'overlap', 'recall', 'criteria', 'source_trace')


def result_record(entry, frame):
    record = entry.deliver(RESULT_KEYS)
    record['reminder'] = {'slip': entry.ref, 'township': entry.group, 'must_submit_by': entry.budget_facts.get('itinerary', {}).get('deadline')}
    return record


KNOWN_CRITERIA = ('minimum_pledge', 'maximum_queue_age', 'planned_population', 'minimum_pool', 'subsidy_min', 'private_share_cap', 'min_annual_reserve', 'minimum_remaining_days', 'available_reviews', 'max_filing_age', 'approval_latency_limit', 'minimum_neighbor_score', 'target_card_length', 'max_report_repeats', 'minimum_hazard_grade', 'coverage_min', 'max_hotspots', 'max_reminders', 'requested_equity')

def attach_bundle(frame):
    status = {'missing': [], 'applied': {}, 'active_release_profiles': len(frame.fund_profiles)}
    requested = [field for field in KNOWN_CRITERIA if field in frame.demand.budget_facts]
    for field in requested:
        values = [item['criteria'][field] for item in frame.reminders if field in item.get('criteria', {})]
        if not values:
            status['missing'].append(field)
            continue
        readings = [proof['observed'] for proof in values]
        status['applied'][field] = {'stage': values[0]['stage'], 'min': min(readings), 'max': max(readings),
                                    'coverage': len(values), 'units': values[0]['units']}
    if requested:
        frame.filing_trace['evidence'] = status


def validate_proof(packet, frame):
    reminder = packet['reminder']
    recorded = reminder.get('must_submit_by')
    if recorded is not None:
        time_left = recorded - frame.demand.at
        if time_left <= 0:
            return False
        packet['township_queue_slot'] = {'category': 'immediate' if time_left <= 25 else 'calendar',
                                         'seconds_left': time_left, 'ref': reminder['slip']}
    return True


from ..schema import checksum


def publication_record(frame):
    if not frame.reminders:
        return
    proof = [value['township_queue_slot'] for value in frame.reminders if 'township_queue_slot' in value]
    origin = {name: frame.fund_profiles[name] for name in ('budget_terms', 'amendment_inbox', 'township_balance', 'reminder_digest') if name in frame.fund_profiles}
    packet = {'records': proof, 'catalogue': origin, 'scope': frame.demand.scope, 'time': frame.demand.at}
    if proof:
        frame.filing_trace['reminder_digest_receipt'] = {'count': len(proof), 'digest': checksum(packet),
                                                         'versions': {key: value['version'] for key, value in origin.items()}}
