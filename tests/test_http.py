from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from unittest import TestCase

from cut.receipts import DeskReceipt
from issue.batches import IssueBook
from issue.replies import receipt
from paper_core import Database, Problem
from proof.revisions import ProofStore
from tests.support import Lab, request, sample


class HttpTests(TestCase):
    def setUp(self):
        lab = Lab()
        self.addCleanup(lab.stop)
        self.lab = lab.start()

    def test_common_initial_partner_required(self):
        fixture = sample()
        self.lab.api('/open', fixture['open'])
        proof = self.lab.api('/freeze', {**fixture['proof'], 'pairs': [['A1', 'B1'], ['A2', 'B2']]})
        unbound = self.lab.api('/initialize_issue', {**self.lab.key(), 'candidates': fixture['initial']}, status=409)
        self.assertEqual(unbound['error'], 'unbound_window')
        self.lab.api('/bind', {**self.lab.key(), 'proof': proof['id']})
        initial = {'left': ['A1', 'A2'], 'right': ['B1', 'B2']}
        view = self.lab.api('/initialize_issue', {**self.lab.key(), 'candidates': initial})
        self.assertEqual(view['choices']['left'], {'A1': 'pending', 'A2': 'pending'})
        self.assertEqual(self.lab.issue('left')['grants'], [])
        no_case = request(self.lab.desks['left'].origin, '/cut_page', query=self.lab.key()).expect(404)
        self.assertIn('unknown_case', no_case.body)
        revised = self.lab.edit({'left': ['A1'], 'right': ['B1']})
        self.assertEqual(revised['choices'], {'left': {'A1': 'available'}, 'right': {'B1': 'available'}})
        self.assertEqual([grant['choice'] for grant in self.lab.issue('left', 2)['grants']], ['A1'])

    def test_browser_escaping_and_wrong_desk(self):
        fixture = sample()
        label = 'A<&"+ 雪'
        proof = self.lab.api('/freeze', {**fixture['proof'], 'left': [{'label': label, 'mm': 12}],
                                         'pairs': [[label, 'B1']]})
        self.lab.prepare(proof=proof, initial={'left': [label], 'right': ['B1']})
        target = self.lab.classroom.origin
        browser = request(target, '/issue_page', {**self.lab.key(), 'desk': 'left', 'revision': 1}, form=True)
        self.assertIn('可领', browser.expect().body)
        grant = self.lab.issue('left')['grants'][0]
        wrong = request(self.lab.desks['right'].origin, '/grants', {'grant': grant}).expect(409).json()
        self.assertEqual(wrong['error'], 'wrong_desk')
        original = self.lab.workpage('left').forms['cut', label]
        bad = request(self.lab.desks['left'].origin, original.action,
                      {**original.fields, 'choice': 'A1'}, form=True).expect(409)
        self.assertIn('invalid_action', bad.body)
        actual = self.lab.submit('left', original)
        self.assertEqual(actual['choice'], label)
        self.assertEqual(self.lab.collect(actual)['receipt'], actual)

    def test_conflicting_receipt_preserves_actual(self):
        self.lab.prepare()
        self.lab.issue('right')
        controls = self.lab.workpage('right').forms
        self.lab.edit()
        historical_close = self.lab.submit('right', controls['close', 'B1'])
        actual = self.lab.submit('right', controls['cut', 'B2'])
        accepted = self.lab.collect(actual)
        self.lab.collect(historical_close)
        db = Database(self.lab.class_db)
        book = IssueBook(db, ProofStore(db))
        actual_data = DeskReceipt.from_data(actual)
        conflicts = (
            replace(actual_data, id='different-receipt', kind='closure'),
            replace(actual_data, choice='B1'),
            replace(actual_data, id='second-actual', choice='B1', grant_id=historical_close['grant_id']),
        )
        for conflict in conflicts:
            with self.subTest(conflict=conflict):
                with self.assertRaises(Problem) as problem, db.transaction(write=True) as connection:
                    receipt(book, connection, self.lab.session, self.lab.window, 'right', conflict.data())
                self.assertEqual(problem.exception.status, 409)
        self.assertEqual(self.lab.count('issue_replies'), 2)
        self.assertEqual(self.lab.count('assembly_actuals'), 1)
        self.assertEqual(self.lab.api('/issue', query=self.lab.key()), accepted['issue'])

    def test_concurrent_close_and_cut_share_one_outcome(self):
        self.lab.prepare()
        self.lab.issue('right')
        forms = self.lab.workpage('right').forms
        origin = self.lab.desks['right'].origin
        cut, close = forms['cut', 'B2'], forms['close', 'B2']
        with ThreadPoolExecutor(max_workers=2) as executor:
            first = executor.submit(request, origin, cut.action, cut.fields, form=True)
            second = executor.submit(self.lab.submit, 'right', close)
            cut_response, close_result = first.result(), second.result()
        if close_result['kind'] == 'closure':
            self.assertEqual(cut_response.status, 409)
            self.assertIn('option_closed', cut_response.body)
        else:
            self.assertEqual(cut_response.status, 200)
            self.assertEqual(self.lab.submit('right', cut), close_result)
            self.assertIn(close_result['id'], cut_response.body)
        self.assertEqual(self.lab.count('local_receipts', 'right'), 1)
