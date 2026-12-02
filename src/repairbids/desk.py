from .journal import AmendmentRegister
from .review_backfill import card_digest
from .schema import ContractError, FilingInquiry, BudgetReview, boolean, checksum, encode, instant, integer, key, text

from .budget_terms import service as budget_terms
from .amendment_inbox import service as amendment_inbox
from .eligibility_signals import service as eligibility_signals
from .filing_calendar import service as filing_calendar
from .case_similarity import service as case_similarity
from .township_balance import service as township_balance
from .reminder_digest import service as reminder_digest

ORDER = (budget_terms, amendment_inbox, eligibility_signals, filing_calendar, case_similarity, township_balance, reminder_digest)
OPERATORS = {module.STAGE: module for module in ORDER}
LEXICON, INVENTORY, *RULES, DELIVERY = ORDER
PROTECTED = ()


def parse_operations(raw):
    commands = raw.get('operations', {})
    if not isinstance(commands, dict) or set(commands) - OPERATORS.keys():
        raise ContractError('unknown_stage', 'operation keys must identify known stages')
    for stage, items in commands.items():
        if not isinstance(items, list) or len(items) > 1000:
            raise ContractError('invalid_patch', stage)
    return commands


def parse_blocks(raw):
    items = raw.get('withdrawals', {})
    if not isinstance(items, dict) or len(items) > 1000:
        raise ContractError('invalid_withdrawals', 'withdrawals must be keyed by reference')
    return {key(ref, 'reference'): boolean(block, ref) for ref, block in items.items()}


def parse_release(raw):
    unexpected = raw.keys() - {'command', 'expected', 'reason', 'operations', 'withdrawals', 'restore', 'backfill'}
    if unexpected:
        raise ContractError('unknown_release_field', min(unexpected))
    identifier = key(raw.get('command'), 'command')
    expected = integer(raw.get('expected'), 'expected', 0, 2**63 - 1)
    restore = raw.get('restore')
    if restore is not None:
        restore = integer(restore, 'restore', 0, 2**63 - 1)
    return identifier, expected, text(raw.get('reason'), 'reason'), restore


BACKFILL_FIELDS = {'ref', 'reviewed_at', 'expires_at'}


def parse_backfills(raw):
    if 'backfill' not in raw:
        return []
    entries = raw['backfill']
    if not isinstance(entries, list) or not entries or len(entries) > 100:
        raise ContractError('invalid_backfill', 'backfill must be a non-empty list of reviewed cards')
    reviewed = []
    for entry in entries:
        if not isinstance(entry, dict) or entry.keys() - BACKFILL_FIELDS:
            raise ContractError('invalid_backfill', 'each backfill names a card and reviewed time')
        reference = key(entry.get('ref'), 'ref')
        stamp = instant(entry.get('reviewed_at'), 'reviewed_at')
        expires = entry.get('expires_at')
        if expires is not None:
            expires = instant(expires, 'expires_at')
            if expires <= stamp:
                raise ContractError('invalid_backfill', 'expires_at must be later than reviewed_at')
        reviewed.append((reference, stamp, expires))
    if len({reference for reference, _, _ in reviewed}) != len(reviewed):
        raise ContractError('duplicate_backfill_key', 'reviewed cards must be distinct')
    return reviewed


class BudgetDesk:
    def __init__(self, filename):
        self.journal = AmendmentRegister(filename)

    def publish(self, incoming):
        intent = dict(zip(('identifier','base','reason','restoration'),parse_release(incoming),strict=True))
        edits = parse_operations(incoming)
        removals = parse_blocks(incoming)
        reviewed = parse_backfills(incoming)
        if intent['restoration'] is not None and any((edits,removals)):
            raise ContractError('mixed_restore','send only the target revision when restoring')
        with self.journal.transaction(change=True) as db:
            mark = checksum(incoming)
            receipt = self.journal.load_replay(db,intent['identifier'],mark)
            if receipt is not None:
                receipt['replayed'] = True
                return receipt
            current = self.journal.head(db)
            if current != intent['base']:
                raise ContractError('revision_conflict',f'current release {current}')
            if intent['restoration'] is not None:
                if reviewed:
                    raise ContractError('mixed_restore', 'send only the target revision when restoring')
                receipt = self.restore_to(db,current,intent)
            elif reviewed and not (edits or removals):
                receipt = self.backfill_to(db,current,intent,reviewed,mark)
            elif reviewed:
                raise ContractError('mixed_backfill', 'send reviewed cards in their own command')
            else:
                receipt = self.apply_to(db,current,intent,edits,removals)
            receipt['replayed'] = False
            db.execute('INSERT INTO commands VALUES (:id,:digest,:response)',
                       {'id':intent['identifier'],'digest':mark,'response':encode(receipt)})
            return receipt

    def restore_to(self, db, current, event):
        origin = event['restoration']
        if db.execute('SELECT revision FROM releases WHERE revision=?',(origin,)).fetchone() is None:
            raise ContractError('unknown_release',str(origin))
        carry = self.journal.read_profiles(db,origin)
        newer = self.journal.read_profiles(db,current)
        for guard in PROTECTED:
            if guard in newer:
                carry[guard] = newer[guard]
        refs = {resource:body[0] for resource,body in carry.items()}
        self.journal.commit_release(db,current+1,current,origin,event['reason'],refs,{})
        return dict(revision=current+1,parent=current,restored_from=origin,profiles=refs,changes={},
                    rejected={},withdrawal_changes=0)

    def backfill_to(self, db, current, event, reviewed, mark):
        inventory = self.journal.read_profiles(db, current).get(INVENTORY.STAGE, (0, '', []))[2]
        present = {row['ref']: row for row in inventory}
        stored = []
        for reference, stamp, expires in reviewed:
            row = present.get(reference)
            if row is None:
                raise ContractError('unknown_backfill_card', reference)
            deadline = row.get('filing_by')
            if deadline is not None and stamp >= deadline:
                raise ContractError('backfill_after_deadline', reference)
            stored.append((reference, stamp, expires, card_digest(row)))
        receipt = self.journal.commit_backfill(db, event['identifier'], mark, current,
                                               event['reason'], stored)
        receipt.update(revision=current, parent=current, restored_from=None, profiles={}, changes={},
                       rejected={}, withdrawal_changes=0)
        return receipt

    def apply_to(self, db, current, event, edits, removals):
        live = self.journal.read_profiles(db,current)
        demand = current + 1
        written = {}
        quarantined = {}
        bindings = {table:record[0] for table,record in live.items()}
        for table in edits:
            number, signature, original = live.get(table, (0,'',[]))
            service = OPERATORS[table]
            normalized, rejected = service.apply_patch(original,edits[table],demand)
            if rejected:
                quarantined[table] = rejected
            if checksum(normalized) != signature and (normalized or original):
                written[table] = {'before':len(original),'after':len(normalized)}
                bindings[table] = demand
                index = INVENTORY.index_rows if table == INVENTORY.STAGE else None
                self.journal.build_profile(db,table,demand,(number,original),normalized,index)
        final = demand if written or removals else current
        if any(table == INVENTORY.STAGE for table in edits):
            inventory = self.journal.read_profiles(db,final).get(INVENTORY.STAGE,(0,'',[]))[2]
            self.journal.prune_backfills(db,inventory)
        if final == demand:
            self.journal.commit_release(db,final,current,None,event['reason'],bindings,removals)
        return {'revision':final,'parent':current,'restored_from':None,'profiles':bindings,
                'changes':written,'rejected':quarantined,'withdrawal_changes':len(removals)}

    def lookup(self, raw, actor=None):
        demand = FilingInquiry.parse(raw, actor)
        with self.journal.transaction(change=True) as db:
            revision = self.journal.head(db)
            source = self.journal.read_profiles(db, revision)
            frame = BudgetReview(demand, previous_amendment=self.journal.remembered(db, demand),
                          withdrawn=self.journal.withdrawal_refs(db))

            for module in ORDER:
                profile, digest, rows = source.get(module.STAGE, (0, '', []))
                frame.fund_profiles[module.STAGE] = {'version': profile, 'digest': digest[:16]}
                if module is INVENTORY:
                    frame.indexed = self.journal.find_refs(db, module.STAGE, profile, frame.fund_terms)
                    frame.reviewed = self.journal.backfilled_refs(db, rows, demand.at)
                module.evaluate(frame, rows)
            exposure = self.journal.record_lookup(db, demand, revision, frame.filing_trace.get('remember'),
                                                  len(frame.reminders), frame.filing_trace.pop('allocation', None))
        if frame.reviewed:
            frame.filing_trace['review_backfill'] = {'reviewed': sorted(frame.reviewed)}
        for private_field in ('remember',):
            frame.filing_trace.pop(private_field, None)
        return {'revision': revision, 'request': exposure, 'profiles': frame.fund_profiles, 'result': frame.reminders,
                'context': frame.filing_trace, 'reasons': dict(sorted(frame.filing_exceptions.items()))}
    def feedback(self, raw, actor=None):
        raise ContractError('unsupported_feedback', 'this workflow does not allocate exposures')

    def status(self):
        with self.journal.transaction() as db:
            parent = self.journal.head(db)
            current = self.journal.read_profiles(db, parent)
            history = [dict(row) for row in db.execute('SELECT * FROM releases ORDER BY revision DESC LIMIT 15')]
            cards = current.get(INVENTORY.STAGE, (0, '', []))[2]
            reviewed = self.journal.recorded_backfills(db, cards)
            return {'revision': parent, 'history': history,
                    'withdrawn': sorted(self.journal.withdrawal_refs(db)),
                    'reviewed': reviewed,
                    'profiles': {stage: {'version': ver, 'rows': len(rows), 'digest': digest[:16]}
                                 for stage, (ver, digest, rows) in current.items()}}
