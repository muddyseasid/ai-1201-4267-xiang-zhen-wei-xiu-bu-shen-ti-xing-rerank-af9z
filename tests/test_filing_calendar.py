import json
from pathlib import Path
from unittest import TestCase

from repairbids.schema import FilingInquiry, RepairReminder, BudgetReview
from repairbids.filing_calendar import service
from repairbids.filing_calendar import decisions as engine


DATA = json.loads((Path(__file__).resolve().parents[1] / 'sample_data' / 'budget_repair_amendments.json').read_text(encoding='utf-8'))
ROWS = DATA['seed']['operations']['filing_calendar']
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


    def test_exclusive_end(self):
        # TRAP-23: a request at an ending boundary cannot create an overlapping assignment.
        rule = ROWS[0]
        state = ready({rule['start_field']: CLOCK-4, rule['end_field']: CLOCK}, **{'filing_at':CLOCK})
        service.evaluate(state, ROWS)
        self.assertEqual(state.filing_exceptions['filing_deadline'], 1)

    def test_retains_extreme_legal_slot(self):
        rule = ROWS[0]
        finish = CLOCK + rule['span'] + rule['cutoff']
        trial = ready({rule['start_field']: CLOCK-4, rule['end_field']: finish}, **{'filing_at':CLOCK})
        service.evaluate(trial, ROWS)
        self.assertEqual(trial.reminder_cards['option'].budget_facts['itinerary']['finish'], finish - rule['cutoff'])

    def test_absent_slot_is_explicit(self):
        draft = ready({})
        service.evaluate(draft, ROWS)
        self.assertEqual(draft.filing_exceptions['missing_window'], 1)
