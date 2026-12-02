import json
from pathlib import Path
from unittest import TestCase

from repairbids.schema import FilingInquiry, RepairReminder, BudgetReview
from repairbids.case_similarity import service
from repairbids.case_similarity import decisions as engine


DATA = json.loads((Path(__file__).resolve().parents[1] / 'sample_data' / 'budget_repair_amendments.json').read_text(encoding='utf-8'))
ROWS = DATA['seed']['operations']['case_similarity']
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


    def test_full_overlap_beats_sparse(self):
        tags = ROWS[0]['tags']
        view = ready({'topics':tags}, **{'repair_scope':tags})
        service.evaluate(view, ROWS)
        self.assertEqual(view.reminder_cards['option'].budget_facts['overlap'], 1)

    def test_zero_targets_have_no_similarity(self):
        self.assertEqual(engine.normalized_overlap([], ['isolated']), 0)

    def test_excludes_unrelated_material(self):
        frame = ready({'topics':['unrelated']})
        service.evaluate(frame, ROWS)
        self.assertEqual(frame.filing_exceptions['repair_topic'], 1)
