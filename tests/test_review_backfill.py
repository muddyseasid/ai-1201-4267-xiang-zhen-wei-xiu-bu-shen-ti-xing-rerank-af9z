import json
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from repairbids.desk import BudgetDesk
from repairbids import review_backfill as rules
from repairbids.schema import BudgetReview, FilingInquiry, RepairReminder
from repairbids.township_balance import decisions as township


DATA = json.loads((Path(__file__).resolve().parents[1] / 'sample_data' / 'budget_repair_amendments.json').read_text(encoding='utf-8'))
CARDS = DATA['seed']['operations']['amendment_inbox']
CLOCK = DATA['demand']['at']


def card(reference, score, deadline, group='north', topics=('roof', 'public')):
    return RepairReminder(reference, reference, group, {'topics': list(topics),
                                                        'itinerary': {'deadline': deadline}}).vote('match', score)


def review(reference, **facts):
    values = {'repair_scope': ['roof', 'public'], 'budget_class': 'maintenance', 'filing_at': CLOCK} | facts
    return BudgetReview(FilingInquiry.parse(DATA['demand'] | {'facts': values}))


class TestBusinessRules(TestCase):
    def test_reviewed_card_is_still_ranked_after_backfill(self):
        # Backfilling records the card as checked; it must not drop out of ordering.
        frame = review('ref')
        frame.reminder_cards['checked'] = card('checked', 3.0, CLOCK + 100)
        frame.reviewed = {'checked': CLOCK - 5}
        from repairbids.reminder_digest import service
        service.evaluate(frame, DATA['seed']['operations']['reminder_digest'])
        self.assertEqual([row['ref'] for row in frame.reminders], ['checked'])

    def test_last_slot_goes_to_unreviewed_near_tie(self):
        # On the last open slot, a reviewed near tie yields to an unreviewed one.
        frame = review('ref')
        frame.demand = replace(frame.demand, limit=1)
        frame.reminder_cards['checked'] = card('checked', 2.5, CLOCK + 60)
        frame.reminder_cards['fresh'] = card('fresh', 2.4, CLOCK + 70)
        frame.reviewed = {'checked': CLOCK - 5}
        picked = rules.prefer_unreviewed(frame.ordered(), lambda entry: entry.score,
                                         frame.reviewed, CLOCK, slots=1)
        self.assertEqual(picked.ref, 'fresh')

    def test_urgent_reviewed_card_keeps_the_slot(self):
        # A checked card that is clearly closer to its deadline must not be bumped.
        frame = review('ref')
        frame.reminder_cards['checked'] = card('checked', 2.5, CLOCK + 20)
        frame.reminder_cards['fresh'] = card('fresh', 2.4, CLOCK + 400)
        frame.reviewed = {'checked': CLOCK - 5}
        picked = rules.prefer_unreviewed(frame.ordered(), lambda entry: entry.score,
                                         frame.reviewed, CLOCK, slots=1)
        self.assertEqual(picked.ref, 'checked')

    def test_unreviewed_leader_is_not_displaced(self):
        frame = review('ref')
        frame.reminder_cards['fresh'] = card('fresh', 2.5, CLOCK + 60)
        frame.reminder_cards['checked'] = card('checked', 2.4, CLOCK + 70)
        frame.reviewed = {'checked': CLOCK - 5}
        picked = rules.prefer_unreviewed(frame.ordered(), lambda entry: entry.score,
                                         frame.reviewed, CLOCK, slots=1)
        self.assertEqual(picked.ref, 'fresh')

    def test_extra_slots_keep_normal_priority(self):
        # Only the last slot redistributes; with room for both, order is untouched.
        frame = review('ref')
        frame.reminder_cards['checked'] = card('checked', 2.5, CLOCK + 60)
        frame.reminder_cards['fresh'] = card('fresh', 2.4, CLOCK + 70)
        frame.reviewed = {'checked': CLOCK - 5}
        picked = rules.prefer_unreviewed(frame.ordered(), lambda entry: entry.score,
                                         frame.reviewed, CLOCK, slots=2)
        self.assertEqual(picked.ref, 'checked')

    def test_distant_relevance_is_not_a_tie(self):
        frame = review('ref')
        frame.reminder_cards['checked'] = card('checked', 3.0, CLOCK + 60)
        frame.reminder_cards['fresh'] = card('fresh', 2.0, CLOCK + 60)
        frame.reviewed = {'checked': CLOCK - 5}
        picked = rules.prefer_unreviewed(frame.ordered(), lambda entry: entry.score,
                                         frame.reviewed, CLOCK, slots=1)
        self.assertEqual(picked.ref, 'checked')

    def test_no_deadline_is_not_a_tie(self):
        frame = review('ref')
        frame.reminder_cards['checked'] = card('checked', 2.5, None)
        frame.reminder_cards['fresh'] = card('fresh', 2.4, CLOCK + 70)
        frame.reviewed = {'checked': CLOCK - 5}
        picked = rules.prefer_unreviewed(frame.ordered(), lambda entry: entry.score,
                                         frame.reviewed, CLOCK, slots=1)
        self.assertEqual(picked.ref, 'checked')


class TestBackfillLifecycle(TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.filename = Path(directory.name) / 'desk.sqlite'
        self.desk = BudgetDesk(self.filename)
        self.desk.publish(DATA['seed'])
        self.command = {'command': 'review-a', 'expected': 1, 'reason': '材料已核对',
                        'backfill': [{'ref': 'replacement-a', 'reviewed_at': CLOCK}]}

    def test_retry_only_takes_effect_once(self):
        first = self.desk.publish(self.command)
        self.assertFalse(first['replayed'])
        again = self.desk.publish(self.command)
        self.assertTrue(again['replayed'])
        with self.desk.journal.transaction() as db:
            rows = db.execute('SELECT count(*) FROM review_backfills').fetchone()[0]
        self.assertEqual(rows, 1)
        # The head revision is untouched: a backfill is a note, not a new profile set.
        self.assertEqual(self.desk.status()['revision'], 1)

    def test_conflicting_retry_is_rejected(self):
        self.desk.publish(self.command)
        changed = self.command | {'reason': 'different reason'}
        with self.assertRaises(Exception) as seen:
            self.desk.publish(changed)
        self.assertEqual(getattr(seen.exception, 'code', None), 'command_conflict')

    def test_next_lookup_counts_backfill(self):
        before = self.desk.lookup(DATA['demand'] | {'limit': 1})
        self.assertEqual([row['ref'] for row in before['result']], ['replacement-a'])
        self.desk.publish(self.command)
        after = self.desk.lookup(DATA['demand'] | {'limit': 1})
        self.assertEqual([row['ref'] for row in after['result']], ['replacement-b'])
        # Both remain available when there is room for both.
        both = self.desk.lookup(DATA['demand'] | {'limit': 2})
        self.assertEqual([row['ref'] for row in both['result']], ['replacement-a', 'replacement-b'])

    def test_amended_card_invalidates_old_backfill(self):
        self.desk.publish(self.command)
        amended = dict(CARDS[0], quality=0.91)
        self.desk.publish({'command': 'amend-a', 'expected': 1, 'reason': '补齐材料并改版',
                           'operations': {'amendment_inbox': [amended]}})
        with self.desk.journal.transaction() as db:
            self.assertEqual(db.execute('SELECT count(*) FROM review_backfills').fetchone()[0], 0)
        after = self.desk.lookup(DATA['demand'] | {'limit': 1, 'at': CLOCK + 1})
        self.assertEqual([row['ref'] for row in after['result']], ['replacement-a'])
        # Replaying the original backfill command does not silently revive it.
        replay = self.desk.publish(self.command)
        self.assertTrue(replay['replayed'])
        again = self.desk.lookup(DATA['demand'] | {'limit': 1, 'at': CLOCK + 1})
        self.assertEqual([row['ref'] for row in again['result']], ['replacement-a'])

    def test_backfill_is_scoped_to_the_card_version(self):
        # Filling against a later-amended listing cannot apply to an older one.
        self.desk.publish(self.command)
        original = dict(CARDS[0], quality=0.91)
        self.desk.publish({'command': 'amend-a', 'expected': 1, 'reason': '补齐材料并改版',
                           'operations': {'amendment_inbox': [original]}})
        fresh = {'command': 'review-a2', 'expected': 2, 'reason': '补核新材料',
                 'backfill': [{'ref': 'replacement-a', 'reviewed_at': CLOCK + 2}]}
        self.desk.publish(fresh)
        after = self.desk.lookup(DATA['demand'] | {'limit': 1, 'at': CLOCK + 3})
        self.assertEqual([row['ref'] for row in after['result']], ['replacement-b'])

    def test_backfill_does_not_apply_before_it_was_recorded(self):
        self.desk.publish(self.command)
        prior = self.desk.lookup(DATA['demand'] | {'limit': 1, 'at': CLOCK - 10})
        self.assertEqual([row['ref'] for row in prior['result']], ['replacement-a'])

    def test_expired_backfill_stops_applying(self):
        command = {'command': 'review-a', 'expected': 1, 'reason': '材料已核对',
                   'backfill': [{'ref': 'replacement-a', 'reviewed_at': CLOCK, 'expires_at': CLOCK + 10}]}
        self.desk.publish(command)
        live = self.desk.lookup(DATA['demand'] | {'limit': 1, 'at': CLOCK + 5})
        self.assertEqual([row['ref'] for row in live['result']], ['replacement-b'])
        stale = self.desk.lookup(DATA['demand'] | {'limit': 1, 'at': CLOCK + 10})
        self.assertEqual([row['ref'] for row in stale['result']], ['replacement-a'])

    def test_unknown_or_late_card_is_rejected(self):
        with self.assertRaises(Exception) as seen:
            self.desk.publish({'command': 'review-missing', 'expected': 1, 'reason': 'x',
                               'backfill': [{'ref': 'replacement-z', 'reviewed_at': CLOCK}]})
        self.assertEqual(getattr(seen.exception, 'code', None), 'unknown_backfill_card')
        with self.assertRaises(Exception) as seen:
            self.desk.publish({'command': 'review-late', 'expected': 1, 'reason': 'x',
                               'backfill': [{'ref': 'replacement-a', 'reviewed_at': 20054}]})
        self.assertEqual(getattr(seen.exception, 'code', None), 'backfill_after_deadline')

    def test_backfill_requires_its_own_command(self):
        mixed = {'command': 'review-mixed', 'expected': 1, 'reason': 'x',
                 'backfill': [{'ref': 'replacement-a', 'reviewed_at': CLOCK}],
                 'operations': {'reminder_digest': [{'ref': 'desk-delivery', 'group_cap': 1,
                                                     'min_score': 0, 'starts': 19880}]}}
        with self.assertRaises(Exception) as seen:
            self.desk.publish(mixed)
        self.assertEqual(getattr(seen.exception, 'code', None), 'mixed_backfill')

    def test_duplicate_reviewed_cards_are_rejected(self):
        doubled = {'command': 'review-double', 'expected': 1, 'reason': 'x',
                   'backfill': [{'ref': 'replacement-a', 'reviewed_at': CLOCK}] * 2}
        with self.assertRaises(Exception) as seen:
            self.desk.publish(doubled)
        self.assertEqual(getattr(seen.exception, 'code', None), 'duplicate_backfill_key')
