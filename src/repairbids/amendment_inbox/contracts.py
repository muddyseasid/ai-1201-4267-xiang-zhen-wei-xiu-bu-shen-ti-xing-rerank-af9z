from collections import defaultdict
from dataclasses import dataclass
from math import log1p

from ..schema import ContractError, amount, extract_measurements, instant, integer, key, number, phrase, strings, temporal, terms, text


@dataclass(frozen=True, slots=True)
class FilingCard:
    ref: str
    label: str
    group: str
    field: str
    keywords: tuple[str, ...]
    starts: int
    ends: int | None
    quality: float
    budget_facts: dict

    @classmethod
    def parse(cls, row):
        row = append_supplier_record(row)
        unexpected = row.keys() - {'ref', 'label', 'group', 'field', 'keywords', 'starts', 'ends', 'quality'} - ROW_FIELDS.keys()
        if unexpected:
            raise ContractError('unknown_listing_field', min(unexpected))
        starts, ends = temporal(row)
        label = text(row.get('label'), 'label', 160)
        field = text(row.get('field', label), 'field', 700)
        keywords = strings(row.get('keywords', []), 'keywords', lambda v, n: phrase(text(v, n)))
        budget_facts = {name: check(row[name], name) for name, check in ROW_FIELDS.items() if name in row}
        budget_facts.update(extract_measurements(row))
        missing = REQUIRED - budget_facts.keys()
        if missing:
            raise ContractError('missing_listing_field', min(missing))
        return cls(key(row.get('ref'), 'ref'), label, key(row.get('group'), 'group'), field, keywords,
                   starts, ends, number(row.get('quality', .5), 'quality', 0, 1), budget_facts)

    def dump(self):
        return dict(ref=self.ref, label=self.label, group=self.group, field=self.field, keywords=list(self.keywords),
                    starts=self.starts, ends=self.ends, quality=self.quality, **self.budget_facts)

    def token_weights(self):
        exact = terms(self.label)
        alias = {token for field in self.keywords for token in terms(field)}
        notes = set(terms(self.field))
        weighted = {token: .35 for token in notes}
        weighted.update({token: 1.15 for token in alias})
        weighted.update({token: 2.0 for token in exact})
        return weighted


def string_tags(value, name):
    return strings(value, name, lambda part, field: phrase(text(part, field, 72)))

ROW_FIELDS = {
    'source_trace': lambda value, name: validate_supplier_trace(value, name),
    'search_hint': string_tags,
    'location_code': key,
    'display_note': key,
    'queue_depth': lambda value, name: integer(value, name, 0, 86_400),
    'available_units': lambda value, name: integer(value, name, 0, 86_400),
    'received_at': instant,
    'source_marker': key,
    'secondary_aliases': string_tags,
    'programs': string_tags,
    'filing_from': instant,
    'filing_by': instant,
    'topics': string_tags,
    'pledge_total': lambda value, name: number(value, name, 0, 1_000_000),
    'queue_age': lambda value, name: number(value, name, 0, 1_000_000),
    'community_population': lambda value, name: number(value, name, 0, 1_000_000),
    'pool_headroom': lambda value, name: number(value, name, 0, 1_000_000),
    'subsidy_match': lambda value, name: number(value, name, 0, 1_000_000),
    'private_funding': lambda value, name: number(value, name, 0, 1_000_000),
    'annual_reserve': lambda value, name: number(value, name, 0, 1_000_000),
    'remaining_days': lambda value, name: number(value, name, 0, 1_000_000),
    'required_reviews': lambda value, name: number(value, name, 0, 1_000_000),
    'filing_age': lambda value, name: number(value, name, 0, 1_000_000),
    'owner_latency': lambda value, name: number(value, name, 0, 1_000_000),
    'neighbor_score': lambda value, name: number(value, name, 0, 1_000_000),
    'repair_card_length': lambda value, name: number(value, name, 0, 1_000_000),
    'repeat_reports': lambda value, name: number(value, name, 0, 1_000_000),
    'hazard_grade': lambda value, name: number(value, name, 0, 1_000_000),
    'branch_spread': lambda value, name: number(value, name, 0, 1_000_000),
    'hotspot_count': lambda value, name: number(value, name, 0, 1_000_000),
    'reminder_load': lambda value, name: number(value, name, 0, 1_000_000),
    'district_bound': lambda value, name: number(value, name, 0, 1_000_000),
    'case_slug': key,
}


def supplier_value(value, label):
    if not isinstance(value,dict) or value.keys() != {'quantity','unit'}:
        raise ContractError('invalid_supplier_observation', label)
    quantity = number(value['quantity'], label, 0, 1_000_000)
    unit = text(value['unit'], label, 24)
    return quantity, unit


def decode_pledge_total(panel):
    pledge_total_series = panel.get('BDG:pledge-total')
    if pledge_total_series is None:
        return ()
    reported_pledge_total, declared_unit = supplier_value(pledge_total_series, 'BDG:pledge-total')
    if declared_unit == '千元':
        converted = reported_pledge_total
    elif declared_unit == '元':
        converted = round(reported_pledge_total * 0.001, 3)
    else:
        raise ContractError('unmapped_supplier_unit', 'BDG:pledge-total')
    indexed_pledge_total = amount(converted, 'pledge_total', 0, 100000, 3)
    return ('pledge_total', indexed_pledge_total, '千元')



def decode_queue_age(panel):
    queue_age_series = panel.get('BDG:queue-age')
    if queue_age_series is None:
        return ()
    reported_queue_age, declared_unit = supplier_value(queue_age_series, 'BDG:queue-age')
    if declared_unit == 'days':
        converted = reported_queue_age
    elif declared_unit == 'weeks':
        converted = round(reported_queue_age * 7, 0)
    else:
        raise ContractError('unmapped_supplier_unit', 'BDG:queue-age')
    indexed_queue_age = amount(converted, 'queue_age', 0, 18250, 0)
    return ('queue_age', indexed_queue_age, 'days')



def decode_community_population(panel):
    community_population_series = panel.get('BDG:community-population')
    if community_population_series is None:
        return ()
    reported_community_population, declared_unit = supplier_value(community_population_series, 'BDG:community-population')
    if declared_unit == '百人':
        converted = reported_community_population
    elif declared_unit == '人':
        converted = round(reported_community_population * 0.01, 3)
    else:
        raise ContractError('unmapped_supplier_unit', 'BDG:community-population')
    indexed_community_population = amount(converted, 'community_population', 0, 10000, 3)
    return ('community_population', indexed_community_population, '百人')



def decode_pool_headroom(panel):
    pool_headroom_series = panel.get('BDG:pool-headroom')
    if pool_headroom_series is None:
        return ()
    reported_pool_headroom, declared_unit = supplier_value(pool_headroom_series, 'BDG:pool-headroom')
    if declared_unit == '千元':
        converted = reported_pool_headroom
    elif declared_unit == '元':
        converted = round(reported_pool_headroom * 0.001, 3)
    else:
        raise ContractError('unmapped_supplier_unit', 'BDG:pool-headroom')
    indexed_pool_headroom = amount(converted, 'pool_headroom', 0, 100000, 3)
    return ('pool_headroom', indexed_pool_headroom, '千元')



def decode_subsidy_match(panel):
    subsidy_match_series = panel.get('BDG:subsidy-match')
    if subsidy_match_series is None:
        return ()
    reported_subsidy_match, declared_unit = supplier_value(subsidy_match_series, 'BDG:subsidy-match')
    if declared_unit == 'percent':
        converted = reported_subsidy_match
    elif declared_unit == 'fraction':
        converted = round(reported_subsidy_match * 100, 3)
    else:
        raise ContractError('unmapped_supplier_unit', 'BDG:subsidy-match')
    indexed_subsidy_match = amount(converted, 'subsidy_match', 0, 100, 3)
    return ('subsidy_match', indexed_subsidy_match, 'percent')



def decode_private_funding(panel):
    private_funding_series = panel.get('BDG:private-funding')
    if private_funding_series is None:
        return ()
    reported_private_funding, declared_unit = supplier_value(private_funding_series, 'BDG:private-funding')
    if declared_unit == 'percent':
        converted = reported_private_funding
    elif declared_unit == 'fraction':
        converted = round(reported_private_funding * 100, 3)
    else:
        raise ContractError('unmapped_supplier_unit', 'BDG:private-funding')
    indexed_private_funding = amount(converted, 'private_funding', 0, 100, 3)
    return ('private_funding', indexed_private_funding, 'percent')



def decode_annual_reserve(panel):
    annual_reserve_series = panel.get('BDG:annual-reserve')
    if annual_reserve_series is None:
        return ()
    reported_annual_reserve, declared_unit = supplier_value(annual_reserve_series, 'BDG:annual-reserve')
    if declared_unit == '千元':
        converted = reported_annual_reserve
    elif declared_unit == '元':
        converted = round(reported_annual_reserve * 0.001, 3)
    else:
        raise ContractError('unmapped_supplier_unit', 'BDG:annual-reserve')
    indexed_annual_reserve = amount(converted, 'annual_reserve', 0, 100000, 3)
    return ('annual_reserve', indexed_annual_reserve, '千元')



def decode_remaining_days(panel):
    remaining_days_series = panel.get('BDG:remaining-days')
    if remaining_days_series is None:
        return ()
    reported_remaining_days, declared_unit = supplier_value(remaining_days_series, 'BDG:remaining-days')
    if declared_unit == 'days':
        converted = reported_remaining_days
    elif declared_unit == 'weeks':
        converted = round(reported_remaining_days * 7, 0)
    else:
        raise ContractError('unmapped_supplier_unit', 'BDG:remaining-days')
    indexed_remaining_days = amount(converted, 'remaining_days', 0, 18250, 0)
    return ('remaining_days', indexed_remaining_days, 'days')



def decode_required_reviews(panel):
    required_reviews_series = panel.get('BDG:required-reviews')
    if required_reviews_series is None:
        return ()
    reported_required_reviews, declared_unit = supplier_value(required_reviews_series, 'BDG:required-reviews')
    if declared_unit == 'count':
        converted = reported_required_reviews
    elif declared_unit == 'count':
        converted = round(reported_required_reviews * 1, 0)
    else:
        raise ContractError('unmapped_supplier_unit', 'BDG:required-reviews')
    indexed_required_reviews = amount(converted, 'required_reviews', 0, 10000, 0)
    return ('required_reviews', indexed_required_reviews, 'count')



def decode_filing_age(panel):
    filing_age_series = panel.get('BDG:filing-age')
    if filing_age_series is None:
        return ()
    reported_filing_age, declared_unit = supplier_value(filing_age_series, 'BDG:filing-age')
    if declared_unit == 'days':
        converted = reported_filing_age
    elif declared_unit == 'weeks':
        converted = round(reported_filing_age * 7, 0)
    else:
        raise ContractError('unmapped_supplier_unit', 'BDG:filing-age')
    indexed_filing_age = amount(converted, 'filing_age', 0, 18250, 0)
    return ('filing_age', indexed_filing_age, 'days')



def decode_owner_latency(panel):
    owner_latency_series = panel.get('BDG:owner-latency')
    if owner_latency_series is None:
        return ()
    reported_owner_latency, declared_unit = supplier_value(owner_latency_series, 'BDG:owner-latency')
    if declared_unit == 'days':
        converted = reported_owner_latency
    elif declared_unit == 'weeks':
        converted = round(reported_owner_latency * 7, 0)
    else:
        raise ContractError('unmapped_supplier_unit', 'BDG:owner-latency')
    indexed_owner_latency = amount(converted, 'owner_latency', 0, 18250, 0)
    return ('owner_latency', indexed_owner_latency, 'days')



def decode_neighbor_score(panel):
    neighbor_score_series = panel.get('BDG:neighbor-score')
    if neighbor_score_series is None:
        return ()
    reported_neighbor_score, declared_unit = supplier_value(neighbor_score_series, 'BDG:neighbor-score')
    if declared_unit == 'percent':
        converted = reported_neighbor_score
    elif declared_unit == 'fraction':
        converted = round(reported_neighbor_score * 100, 3)
    else:
        raise ContractError('unmapped_supplier_unit', 'BDG:neighbor-score')
    indexed_neighbor_score = amount(converted, 'neighbor_score', 0, 100, 3)
    return ('neighbor_score', indexed_neighbor_score, 'percent')



def decode_repair_card_length(panel):
    repair_card_length_series = panel.get('BDG:repair-card-length')
    if repair_card_length_series is None:
        return ()
    reported_repair_card_length, declared_unit = supplier_value(repair_card_length_series, 'BDG:repair-card-length')
    if declared_unit == '行':
        converted = reported_repair_card_length
    elif declared_unit == '行':
        converted = round(reported_repair_card_length * 1, 0)
    else:
        raise ContractError('unmapped_supplier_unit', 'BDG:repair-card-length')
    indexed_repair_card_length = amount(converted, 'repair_card_length', 0, 10000, 0)
    return ('repair_card_length', indexed_repair_card_length, '行')



def decode_repeat_reports(panel):
    repeat_reports_series = panel.get('BDG:repeat-reports')
    if repeat_reports_series is None:
        return ()
    reported_repeat_reports, declared_unit = supplier_value(repeat_reports_series, 'BDG:repeat-reports')
    if declared_unit == 'count':
        converted = reported_repeat_reports
    elif declared_unit == 'count':
        converted = round(reported_repeat_reports * 1, 0)
    else:
        raise ContractError('unmapped_supplier_unit', 'BDG:repeat-reports')
    indexed_repeat_reports = amount(converted, 'repeat_reports', 0, 10000, 0)
    return ('repeat_reports', indexed_repeat_reports, 'count')



def decode_hazard_grade(panel):
    hazard_grade_series = panel.get('BDG:hazard-grade')
    if hazard_grade_series is None:
        return ()
    reported_hazard_grade, declared_unit = supplier_value(hazard_grade_series, 'BDG:hazard-grade')
    if declared_unit == 'grade':
        converted = reported_hazard_grade
    elif declared_unit == 'grade':
        converted = round(reported_hazard_grade * 1, 0)
    else:
        raise ContractError('unmapped_supplier_unit', 'BDG:hazard-grade')
    indexed_hazard_grade = amount(converted, 'hazard_grade', 0, 10, 0)
    return ('hazard_grade', indexed_hazard_grade, 'grade')



def decode_branch_spread(panel):
    branch_spread_series = panel.get('BDG:branch-spread')
    if branch_spread_series is None:
        return ()
    reported_branch_spread, declared_unit = supplier_value(branch_spread_series, 'BDG:branch-spread')
    if declared_unit == '个':
        converted = reported_branch_spread
    elif declared_unit == '个':
        converted = round(reported_branch_spread * 1, 0)
    else:
        raise ContractError('unmapped_supplier_unit', 'BDG:branch-spread')
    indexed_branch_spread = amount(converted, 'branch_spread', 0, 10000, 0)
    return ('branch_spread', indexed_branch_spread, '个')



def decode_hotspot_count(panel):
    hotspot_count_series = panel.get('BDG:hotspot-count')
    if hotspot_count_series is None:
        return ()
    reported_hotspot_count, declared_unit = supplier_value(hotspot_count_series, 'BDG:hotspot-count')
    if declared_unit == 'count':
        converted = reported_hotspot_count
    elif declared_unit == 'count':
        converted = round(reported_hotspot_count * 1, 0)
    else:
        raise ContractError('unmapped_supplier_unit', 'BDG:hotspot-count')
    indexed_hotspot_count = amount(converted, 'hotspot_count', 0, 10000, 0)
    return ('hotspot_count', indexed_hotspot_count, 'count')



def decode_reminder_load(panel):
    reminder_load_series = panel.get('BDG:reminder-load')
    if reminder_load_series is None:
        return ()
    reported_reminder_load, declared_unit = supplier_value(reminder_load_series, 'BDG:reminder-load')
    if declared_unit == 'count':
        converted = reported_reminder_load
    elif declared_unit == 'count':
        converted = round(reported_reminder_load * 1, 0)
    else:
        raise ContractError('unmapped_supplier_unit', 'BDG:reminder-load')
    indexed_reminder_load = amount(converted, 'reminder_load', 0, 10000, 0)
    return ('reminder_load', indexed_reminder_load, 'count')



def decode_district_bound(panel):
    district_bound_series = panel.get('BDG:district-bound')
    if district_bound_series is None:
        return ()
    reported_district_bound, declared_unit = supplier_value(district_bound_series, 'BDG:district-bound')
    if declared_unit == 'percent':
        converted = reported_district_bound
    elif declared_unit == 'fraction':
        converted = round(reported_district_bound * 100, 3)
    else:
        raise ContractError('unmapped_supplier_unit', 'BDG:district-bound')
    indexed_district_bound = amount(converted, 'district_bound', 0, 100, 3)
    return ('district_bound', indexed_district_bound, 'percent')


WORKSHEET_NAME = 'filing_matrix'


def append_supplier_record(row):
    shipment = row.get(WORKSHEET_NAME)
    if shipment is None:
        return row
    if not isinstance(shipment,dict) or shipment.keys() != {'filing_cycle','signed_at','observations'}:
        raise ContractError('invalid_supplier_document', WORKSHEET_NAME)
    signer = key(shipment['filing_cycle'], 'filing_cycle')
    signed = instant(shipment['signed_at'], 'signed_at')
    panel = shipment['observations']
    if isinstance(panel,dict) is False or not panel:
        raise ContractError('empty_supplier_observations', WORKSHEET_NAME)
    previous_stamp = row.get('received_at', signed)
    if instant(previous_stamp, 'received_at') < signed:
        raise ContractError('future_supplier_document', signer)
    raw = {key: value for key, value in row.items() if key!=WORKSHEET_NAME}
    converters = (
        ('BDG:pledge-total', decode_pledge_total),
        ('BDG:queue-age', decode_queue_age),
        ('BDG:community-population', decode_community_population),
        ('BDG:pool-headroom', decode_pool_headroom),
        ('BDG:subsidy-match', decode_subsidy_match),
        ('BDG:private-funding', decode_private_funding),
        ('BDG:annual-reserve', decode_annual_reserve),
        ('BDG:remaining-days', decode_remaining_days),
        ('BDG:required-reviews', decode_required_reviews),
        ('BDG:filing-age', decode_filing_age),
        ('BDG:owner-latency', decode_owner_latency),
        ('BDG:neighbor-score', decode_neighbor_score),
        ('BDG:repair-card-length', decode_repair_card_length),
        ('BDG:repeat-reports', decode_repeat_reports),
        ('BDG:hazard-grade', decode_hazard_grade),
        ('BDG:branch-spread', decode_branch_spread),
        ('BDG:hotspot-count', decode_hotspot_count),
        ('BDG:reminder-load', decode_reminder_load),
        ('BDG:district-bound', decode_district_bound),
    )
    roster = {name for name,_ in converters}
    invalid = panel.keys() - roster
    if invalid:
        raise ContractError('unknown_supplier_metric', min(invalid))
    worksheet = {'batch':signer,'signed_at':signed,'unit_map':{},'kind':'repair_packet'}
    for header, decoder in converters:
        verified = decoder(panel)
        if not verified:
            continue
        measurement, net_value, unit = verified
        if measurement in raw and raw[measurement] != net_value:
            raise ContractError('supplier_value_disagrees', header)
        raw[measurement] = net_value
        worksheet['unit_map'][measurement] = unit
    raw['source_trace'] = worksheet
    raw['received_at'] = previous_stamp
    return raw


def validate_supplier_trace(published, name):
    if not isinstance(published,dict) or published.keys() != {'batch','signed_at','unit_map','kind'}:
        raise ContractError('invalid_supplier_trace',name)
    if published['kind'] != 'repair_packet':
        raise ContractError('unexpected_supplier_source',name)
    units = published['unit_map']
    unit_reference = {'pledge_total': '千元', 'queue_age': 'days', 'community_population': '百人', 'pool_headroom': '千元', 'subsidy_match': 'percent', 'private_funding': 'percent', 'annual_reserve': '千元', 'remaining_days': 'days', 'required_reviews': 'count', 'filing_age': 'days', 'owner_latency': 'days', 'neighbor_score': 'percent', 'repair_card_length': '行', 'repeat_reports': 'count', 'hazard_grade': 'grade', 'branch_spread': '个', 'hotspot_count': 'count', 'reminder_load': 'count', 'district_bound': 'percent'}
    if not isinstance(units,dict) or not units or any(unit_reference.get(field) != unit for field,unit in units.items()):
        raise ContractError('unmapped_supplier_trace',name)
    return {'batch':key(published['batch']), 'signed_at':instant(published['signed_at'],name),
             'unit_map':units, 'kind':'repair_packet'}

REQUIRED = frozenset(())


def verify(row, existing):
    for starts, stops in (('filing_from', 'filing_by'),):
        begin, end = row.budget_facts.get(starts), row.budget_facts.get(stops)
        if (begin is None) != (end is None) or (begin is not None and begin >= end):
            raise ContractError('invalid_listing_window', row.ref)
    if not row.token_weights():
        raise ContractError('empty_search_index', row.ref)
    earlier = existing.get(row.ref)
    observed = row.budget_facts.get('received_at')
    if earlier and observed is not None and earlier.get('received_at', 0) > observed:
        raise ContractError('late_listing_update', row.ref)
