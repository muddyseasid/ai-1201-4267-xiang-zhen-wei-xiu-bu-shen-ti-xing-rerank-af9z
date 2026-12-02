import json
from pathlib import Path
from unittest import TestCase

from repairbids.schema import FilingInquiry, RepairReminder, BudgetReview
from repairbids.township_balance import service
from repairbids.township_balance import decisions as engine


DATA = json.loads((Path(__file__).resolve().parents[1] / 'sample_data' / 'budget_repair_amendments.json').read_text(encoding='utf-8'))
ROWS = DATA['seed']['operations']['township_balance']
BASE_FACTS = ('repair_scope', 'budget_class', 'filing_at')
CLOCK = DATA['demand']['at']


def incoming(at=CLOCK, **budget_facts):
    request = DATA['demand'] | {'at': at, 'facts': {name: value for name, value in DATA['demand']['facts'].items()
                                                    if name in BASE_FACTS} | budget_facts}
    return BudgetReview(FilingInquiry.parse(request))



def ready(values, **request):
    frame = incoming(**request)
    frame.reminder_cards['option'] = RepairReminder('option','candidate','north',values)
    return frame


class TestBusinessRules(TestCase):
    def test_reject_duplicate_references(self):
        # TRAP-14: same sheet has two competing updates for a single business key.
        updates = [ROWS[0], ROWS[0]]
        stored, denied = service.apply_patch([], updates, 1)
        self.assertEqual(stored, [])
        self.assertEqual([row['code'] for row in denied], ['duplicate_patch_key'] * 2)

    def test_all_supplied_rows_round_trip(self):
        stored, denied = service.apply_patch([], ROWS, 1)
        self.assertEqual(denied, [])
        self.assertEqual(len(stored), len(ROWS))
        actual = [type(row['ref']) for row in stored]
        self.assertEqual(actual, [str] * len(ROWS))

    def test_tombstone_writes_one_record(self):
        stored, _ = service.apply_patch([], ROWS, 1)
        after, denied = service.apply_patch(stored, [{'ref': ROWS[0]['ref'], 'delete': True}], 2)
        self.assertEqual(denied, [])
        self.assertEqual(len(after), len(stored) - 1)
        self.assertNotIn(ROWS[0]['ref'], {row['ref'] for row in after})


    def test_group_cap_preserves_next_group(self):
        profile = ready({'topics':['cluster']})
        profile.reminder_cards['sibling'] = RepairReminder('sibling', 'close', 'north', {'topics':['cluster']})
        profile.reminder_cards['far'] = RepairReminder('far', 'other', 'south', {'topics':['different']})
        service.evaluate(profile, ROWS)
        self.assertIn('far', profile.reminder_cards)
        self.assertEqual(sum(entry.group == 'north' for entry in profile.reminder_cards.values()), 1)

    def test_empty_signatures_produce_no_penalty(self):
        self.assertEqual(engine.duplicate_fraction([], []), 0)

    def test_repeated_tags_do_not_inflate_penalty(self):
        self.assertEqual(engine.duplicate_fraction(['line','line'], ['line']), 1)
