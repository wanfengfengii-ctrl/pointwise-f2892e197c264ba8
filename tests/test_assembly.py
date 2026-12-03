from unittest import TestCase

from paper_core import Database
from tests.support import Lab, sample, scenario


class AssemblyTests(TestCase):
    def setUp(self):
        lab = Lab()
        self.addCleanup(lab.stop)
        self.lab = lab.start()

    def cut(self, side, choice, window=None):
        self.lab.issue(side, window=window)
        controls = self.lab.workpage(side, window).forms
        return self.lab.submit(side, controls['cut', choice])

    def test_joined(self):
        proof = self.lab.prepare()
        a1 = self.cut('left', 'A1')
        self.lab.collect(a1)
        b2 = self.cut('right', 'B2')
        missing = self.lab.pair(a1['id'], b2['id'], status=404)
        self.assertEqual(missing['error'], 'missing_actual')
        self.assertEqual(self.lab.count('assemblies'), 0)
        self.lab.collect(b2)
        reversed_pair = self.lab.pair(b2['id'], a1['id'], status=409)
        self.assertEqual(reversed_pair['error'], 'wrong_actual_scope')
        same_side = self.lab.pair(a1['id'], a1['id'], status=409)
        self.assertEqual(same_side['error'], 'wrong_actual_scope')
        self.assertEqual(self.lab.count('assemblies'), 0)
        record = self.lab.pair(a1['id'], b2['id'])
        self.assertEqual(record['pair'], ['A1', 'B2'])
        self.assertEqual((record['left'], record['right'], record['proof']), (a1, b2, proof['id']))
        self.assertEqual(self.lab.pair(a1['id'], b2['id']), record)
        unknown = self.lab.api('/archive', query={'id': 'unknown'}, status=404)
        self.assertEqual(unknown['error'], 'unknown_assembly')
        fixture = sample()
        next_lesson = self.lab.api('/open', {**fixture['open'], 'session': 'next-week'})
        newer = self.lab.api('/freeze', {**fixture['proof'], 'pairs': [['A1', 'B1']]})
        self.lab.api('/bind', {**self.lab.key(session=next_lesson['id']), 'proof': newer['id']})
        self.assertNotEqual(newer['id'], proof['id'])
        archived = self.lab.api('/archive', query={'id': record['id']})
        self.assertEqual(archived, record)
        self.assertEqual(self.lab.count('assemblies'), 1)
        scenario('joined', {'labels': ['A1', 'B2'], 'mm': [12, 18], 'proof': proof['id']},
                 ['A1', 'B2'], record['pair'], {'left': a1, 'right': b2, 'proof': proof['id']},
                 {key: archived[key] for key in ('left', 'right', 'proof')},
                 ['join/intake.py', 'join/compatibility.py', 'join/assembly.py', 'join/archive.py'],
                 '冻结三对明列 A1/B2 并允许 12 与 18 毫米实裁相配，旧卷应保存实际交来的两单')

    def test_wrong_window(self):
        proof = self.lab.prepare(windows=['w1', 'w2'])
        left = self.cut('left', 'A1', 'w1')
        other = self.cut('right', 'B2', 'w2')
        self.assertEqual((left['proof'], other['proof']), (proof['id'], proof['id']))
        self.lab.collect(left, 'w1')
        wrong_receipt = self.lab.collect(other, 'w1', status=409)
        self.assertEqual(wrong_receipt['error'], 'wrong_receipt_scope')
        self.lab.collect(other, 'w2')
        mixed = self.lab.pair(left['id'], other['id'], 'w1', status=409)
        self.assertEqual(mixed['error'], 'wrong_actual_scope')
        self.assertEqual(self.lab.count('assemblies'), 0)
        correct = self.cut('right', 'B1', 'w1')
        self.lab.collect(correct, 'w1')
        self.assertEqual(self.lab.pair(left['id'], correct['id'], 'w1')['pair'], ['A1', 'B1'])
        close = self.lab.api('/close', {'session': self.lab.session}, status=409)
        self.assertEqual(close['error'], 'lesson_incomplete')
        self.assertIn('w2', close['message'])
        self.assertFalse(self.lab.api('/session', query={'session': self.lab.session})['closed'])

    def test_join_rejects_incompatible_actuals(self):
        proof = self.lab.prepare()
        right = self.cut('right', 'B2')
        # Exercise the assembly barrier with a historical A2 commitment already present.
        # Normal issuance would keep A2 pending while the right desk can cut B2.
        db = Database(self.lab.class_db)
        with db.transaction(write=True) as connection:
            connection.execute('''
                INSERT INTO issue_grants (id, session, window, desk, side, proof, revision, choice)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ''', ('historical-A2', self.lab.session, self.lab.window, 'left', 'left', proof['id'], 1, 'A2'))
        delivery = self.lab.api('/deliver', {'id': 'historical-A2'})
        self.assertEqual(delivery['delivery'][0]['status'], 'delivered')
        left = self.lab.submit('left', self.lab.workpage('left').forms['cut', 'A2'])
        self.lab.collect(left)
        self.lab.collect(right)
        result = self.lab.pair(left['id'], right['id'], status=409)
        self.assertEqual(result['error'], 'incompatible_pair')
        self.assertEqual(self.lab.count('assembly_actuals'), 2)
        self.assertEqual(self.lab.count('assemblies'), 0)

    def test_closeout(self):
        self.lab.prepare(windows=['w1', 'w2'])
        opening = {'session': self.lab.session}
        self.assertEqual(self.lab.api('/close', opening, status=409)['error'], 'lesson_incomplete')
        sealed = []
        for window in ('w1', 'w2'):
            a1 = self.cut('left', 'A1', window)
            b1 = self.cut('right', 'B1', window)
            self.lab.collect(a1, window)
            self.lab.collect(b1, window)
            sealed.append(self.lab.pair(a1['id'], b1['id'], window))
        self.lab.stop_classroom()
        self.lab.start_classroom()
        closed = self.lab.api('/close', opening)
        self.assertTrue(closed['closed'])
        self.assertEqual(self.lab.api('/close', opening), closed)
        self.assertEqual(self.lab.api('/open', {**sample()['open'], 'windows': ['w2', 'w1']}), closed)
        for record in sealed:
            self.assertEqual(self.lab.api('/archive', query={'id': record['id']}), record)
