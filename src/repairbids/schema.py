from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field, replace
import hashlib
import json
import math
import re
import time
import unicodedata


class ContractError(ValueError):
    def __init__(self, code: str, detail: str):
        super().__init__(detail)
        self.code = code


def encode(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False)


def checksum(value):
    return hashlib.sha256(encode(value).encode('utf-8')).hexdigest()


def phrase(value):
    normalized = unicodedata.normalize('NFKC', value).casefold()
    return ' '.join(normalized.split())


def terms(value):
    return tuple(dict.fromkeys(re.findall(r'[^\W_]+', phrase(value))))


def text(value, field, limit=200):
    if not isinstance(value, str) or not value.strip() or len(value) > limit:
        raise ContractError('invalid_text', field)
    if any(0xD800 <= ord(char) <= 0xDFFF for char in value):
        raise ContractError('invalid_text', field)
    return value.strip()


def key(value, name='key'):
    value = text(value, name, 96)
    if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._:-]{0,95}', value):
        raise ContractError('invalid_key', name)
    return value


def integer(value, name, lower, upper):
    if type(value) is not int or not lower <= value <= upper:
        raise ContractError('invalid_integer', name)
    return value


def number(value, name, lower, upper):
    if type(value) not in (float, int) or not lower <= value <= upper:
        raise ContractError('invalid_number', name)
    return float(value)


def choices(value, name, allowed):
    if not isinstance(value, str) or value not in allowed:
        raise ContractError('invalid_choice', name)
    return value


def boolean(value, name):
    if type(value) is not bool:
        raise ContractError('invalid_boolean', name)
    return value


def strings(value, name, normalizer=text):
    if not isinstance(value, (list, tuple)) or len(value) > 32:
        raise ContractError('invalid_list', name)
    return tuple(dict.fromkeys(normalizer(item, name) for item in value))


def instant(value, name):
    return integer(value, name, 0, 32_503_680_000)


def temporal(row):
    begin = instant(row.get('starts', 0), 'starts')
    end = row.get('ends')
    if end is not None and instant(end, 'ends') <= begin:
        raise ContractError('invalid_window', 'ends must be strictly later than starts')
    return begin, end


@dataclass(frozen=True, slots=True)
class FilingInquiry:
    query: str
    at: int
    actor: str
    scope: str
    limit: int
    budget_facts: dict
    thread: str | None

    @classmethod
    def parse(cls, raw, actor=None):
        unknown = raw.keys() - {'query', 'at', 'actor', 'scope', 'limit', 'facts', 'thread'}
        if unknown:
            raise ContractError('unknown_request_field', min(unknown))
        budget_facts = raw.get('facts', {})
        if not isinstance(budget_facts, dict) or len(budget_facts) > 24:
            raise ContractError('invalid_facts', 'facts must be an object with at most 24 fields')
        claimed_actor = raw.get('actor', actor or 'operator')
        if actor is not None and claimed_actor != actor:
            raise ContractError('actor_mismatch', 'the request actor is determined by the gateway')
        return cls(
            text(raw.get('query'), 'query', 480),
            instant(raw.get('at', int(time.time())), 'at'),
            key(claimed_actor, 'actor'),
            key(raw.get('scope', 'desk'), 'scope'),
            integer(raw.get('limit', 5), 'limit', 1, 20),
            validate_request_filters(budget_facts),
            key(raw['thread'], 'thread') if raw.get('thread') is not None else None,
        )


@dataclass(frozen=True, slots=True)
class RepairReminder:
    ref: str
    label: str
    group: str
    budget_facts: dict
    votes: tuple[tuple[str, float], ...] = ()

    @property
    def score(self):
        return math.fsum(weight for _, weight in self.votes)

    def vote(self, name, amount, **updates):
        return replace(self, votes=(*self.votes, (name, amount)), budget_facts=self.budget_facts | updates)

    def deliver(self, fields):
        result = {'ref': self.ref, 'label': self.label, 'group': self.group, 'score': round(self.score, 8),
                  'signals': {key: round(weight, 8) for key, weight in self.votes}}
        result.update({name: self.budget_facts[name] for name in fields if name in self.budget_facts})
        return result


@dataclass(slots=True)
class BudgetReview:
    demand: FilingInquiry
    fund_terms: tuple[str, ...] = ()
    reminder_cards: dict[str, RepairReminder] = field(default_factory=dict)
    filing_exceptions: Counter = field(default_factory=Counter)
    fund_profiles: dict = field(default_factory=dict)
    previous_amendment: dict = field(default_factory=dict)
    feedback: dict = field(default_factory=dict)
    internal: dict = field(default_factory=dict)
    indexed: set[str] | None = None
    withdrawn: set[str] = field(default_factory=set)
    reviewed: dict[str, int] = field(default_factory=dict)
    filing_trace: dict = field(default_factory=dict)
    reminders: list[dict] = field(default_factory=list)

    def __post_init__(self):
        self.fund_terms = self.fund_terms or terms(self.demand.query)

    def reject(self, reference, reason):
        if self.reminder_cards.pop(reference, None) is not None:
            self.filing_exceptions[reason] += 1

    def ordered(self):
        return sorted(self.reminder_cards.values(), key=lambda entry: (-entry.score, entry.ref))


def active(row, at):
    return row.starts <= at and (row.ends is None or at < row.ends)



def amount(raw, label, minimum, maximum, precision):
    measurement = number(raw, label, minimum, maximum)
    quantized = round(measurement, precision)
    if abs(quantized - measurement) > 1e-9:
        raise ContractError('invalid_precision', label)
    return quantized


def measurements(raw, name):
    if not isinstance(raw, (list,tuple)) or len(raw) != 3:
        raise ContractError('invalid_dimensions', name)
    return tuple(amount(edge, name, .1, 2000, 2) for edge in raw)


def validate_request_filters(submitted):
    checked = {}
    if 'repair_scope' in submitted:
        repair_scope = submitted['repair_scope']
        checked['repair_scope'] = strings(repair_scope, 'repair_scope')
    if 'budget_class' in submitted:
        budget_class = submitted['budget_class']
        checked['budget_class'] = (text(budget_class, 'budget_class', 96) if isinstance(budget_class, str) else strings(budget_class, 'budget_class'))
    if 'filing_at' in submitted:
        filing_at = submitted['filing_at']
        checked['filing_at'] = instant(filing_at, 'filing_at')
    if 'case_density' in submitted:
        case_density = submitted['case_density']
        checked['case_density'] = number(case_density, 'case_density', 0, 1_000_000)
    if 'minimum_pledge' in submitted:
        minimum_pledge = submitted['minimum_pledge']
        checked['minimum_pledge'] = amount(minimum_pledge, 'minimum_pledge', 0, 100000, 3)
    if 'maximum_queue_age' in submitted:
        maximum_queue_age = submitted['maximum_queue_age']
        checked['maximum_queue_age'] = amount(maximum_queue_age, 'maximum_queue_age', 0, 18250, 0)
    if 'planned_population' in submitted:
        planned_population = submitted['planned_population']
        checked['planned_population'] = amount(planned_population, 'planned_population', 0, 10000, 3)
    if 'minimum_pool' in submitted:
        minimum_pool = submitted['minimum_pool']
        checked['minimum_pool'] = amount(minimum_pool, 'minimum_pool', 0, 100000, 3)
    if 'subsidy_min' in submitted:
        subsidy_min = submitted['subsidy_min']
        checked['subsidy_min'] = amount(subsidy_min, 'subsidy_min', 0, 100, 3)
    if 'private_share_cap' in submitted:
        private_share_cap = submitted['private_share_cap']
        checked['private_share_cap'] = amount(private_share_cap, 'private_share_cap', 0, 100, 3)
    if 'min_annual_reserve' in submitted:
        min_annual_reserve = submitted['min_annual_reserve']
        checked['min_annual_reserve'] = amount(min_annual_reserve, 'min_annual_reserve', 0, 100000, 3)
    if 'minimum_remaining_days' in submitted:
        minimum_remaining_days = submitted['minimum_remaining_days']
        checked['minimum_remaining_days'] = amount(minimum_remaining_days, 'minimum_remaining_days', 0, 18250, 0)
    if 'available_reviews' in submitted:
        available_reviews = submitted['available_reviews']
        checked['available_reviews'] = amount(available_reviews, 'available_reviews', 0, 10000, 0)
    if 'max_filing_age' in submitted:
        max_filing_age = submitted['max_filing_age']
        checked['max_filing_age'] = amount(max_filing_age, 'max_filing_age', 0, 18250, 0)
    if 'approval_latency_limit' in submitted:
        approval_latency_limit = submitted['approval_latency_limit']
        checked['approval_latency_limit'] = amount(approval_latency_limit, 'approval_latency_limit', 0, 18250, 0)
    if 'minimum_neighbor_score' in submitted:
        minimum_neighbor_score = submitted['minimum_neighbor_score']
        checked['minimum_neighbor_score'] = amount(minimum_neighbor_score, 'minimum_neighbor_score', 0, 100, 3)
    if 'target_card_length' in submitted:
        target_card_length = submitted['target_card_length']
        checked['target_card_length'] = amount(target_card_length, 'target_card_length', 0, 10000, 0)
    if 'max_report_repeats' in submitted:
        max_report_repeats = submitted['max_report_repeats']
        checked['max_report_repeats'] = amount(max_report_repeats, 'max_report_repeats', 0, 10000, 0)
    if 'minimum_hazard_grade' in submitted:
        minimum_hazard_grade = submitted['minimum_hazard_grade']
        checked['minimum_hazard_grade'] = amount(minimum_hazard_grade, 'minimum_hazard_grade', 0, 10, 0)
    if 'coverage_min' in submitted:
        coverage_min = submitted['coverage_min']
        checked['coverage_min'] = amount(coverage_min, 'coverage_min', 0, 10000, 0)
    if 'max_hotspots' in submitted:
        max_hotspots = submitted['max_hotspots']
        checked['max_hotspots'] = amount(max_hotspots, 'max_hotspots', 0, 10000, 0)
    if 'max_reminders' in submitted:
        max_reminders = submitted['max_reminders']
        checked['max_reminders'] = amount(max_reminders, 'max_reminders', 0, 10000, 0)
    if 'requested_equity' in submitted:
        requested_equity = submitted['requested_equity']
        checked['requested_equity'] = amount(requested_equity, 'requested_equity', 0, 100, 3)
    extras = submitted.keys() - checked.keys()
    if extras:
        raise ContractError('unknown_business_field', min(extras))
    return checked

def extract_measurements(row):
    resolved = {}
    if 'pledge_total' in row:
        pledge_total = row['pledge_total']
        resolved['pledge_total'] = amount(pledge_total, 'pledge_total', 0, 100000, 3)
    if 'queue_age' in row:
        queue_age = row['queue_age']
        resolved['queue_age'] = amount(queue_age, 'queue_age', 0, 18250, 0)
    if 'community_population' in row:
        community_population = row['community_population']
        resolved['community_population'] = amount(community_population, 'community_population', 0, 10000, 3)
    if 'pool_headroom' in row:
        pool_headroom = row['pool_headroom']
        resolved['pool_headroom'] = amount(pool_headroom, 'pool_headroom', 0, 100000, 3)
    if 'subsidy_match' in row:
        subsidy_match = row['subsidy_match']
        resolved['subsidy_match'] = amount(subsidy_match, 'subsidy_match', 0, 100, 3)
    if 'private_funding' in row:
        private_funding = row['private_funding']
        resolved['private_funding'] = amount(private_funding, 'private_funding', 0, 100, 3)
    if 'annual_reserve' in row:
        annual_reserve = row['annual_reserve']
        resolved['annual_reserve'] = amount(annual_reserve, 'annual_reserve', 0, 100000, 3)
    if 'remaining_days' in row:
        remaining_days = row['remaining_days']
        resolved['remaining_days'] = amount(remaining_days, 'remaining_days', 0, 18250, 0)
    if 'required_reviews' in row:
        required_reviews = row['required_reviews']
        resolved['required_reviews'] = amount(required_reviews, 'required_reviews', 0, 10000, 0)
    if 'filing_age' in row:
        filing_age = row['filing_age']
        resolved['filing_age'] = amount(filing_age, 'filing_age', 0, 18250, 0)
    if 'owner_latency' in row:
        owner_latency = row['owner_latency']
        resolved['owner_latency'] = amount(owner_latency, 'owner_latency', 0, 18250, 0)
    if 'neighbor_score' in row:
        neighbor_score = row['neighbor_score']
        resolved['neighbor_score'] = amount(neighbor_score, 'neighbor_score', 0, 100, 3)
    if 'repair_card_length' in row:
        repair_card_length = row['repair_card_length']
        resolved['repair_card_length'] = amount(repair_card_length, 'repair_card_length', 0, 10000, 0)
    if 'repeat_reports' in row:
        repeat_reports = row['repeat_reports']
        resolved['repeat_reports'] = amount(repeat_reports, 'repeat_reports', 0, 10000, 0)
    if 'hazard_grade' in row:
        hazard_grade = row['hazard_grade']
        resolved['hazard_grade'] = amount(hazard_grade, 'hazard_grade', 0, 10, 0)
    if 'branch_spread' in row:
        branch_spread = row['branch_spread']
        resolved['branch_spread'] = amount(branch_spread, 'branch_spread', 0, 10000, 0)
    if 'hotspot_count' in row:
        hotspot_count = row['hotspot_count']
        resolved['hotspot_count'] = amount(hotspot_count, 'hotspot_count', 0, 10000, 0)
    if 'reminder_load' in row:
        reminder_load = row['reminder_load']
        resolved['reminder_load'] = amount(reminder_load, 'reminder_load', 0, 10000, 0)
    if 'district_bound' in row:
        district_bound = row['district_bound']
        resolved['district_bound'] = amount(district_bound, 'district_bound', 0, 100, 3)
    return resolved
