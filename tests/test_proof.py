from copy import deepcopy
from unittest import TestCase

from tests.support import Lab, sample, scenario


class ProofTests(TestCase):
    def setUp(self):
        lab = Lab()
        self.addCleanup(lab.stop)
        self.lab = lab.start()

    def test_freeze_good(self):
        fixture = sample()
        self.lab.api('/open', fixture['open'])
        submitted = fixture['proof']
        submitted['pairs'] = [['A2', 'B1'], ['A1', 'B2'], ['A1', 'B1'], ['A1', 'B2']]
        proof = self.lab.api('/freeze', submitted)
        readback = self.lab.api('/proof', query={'id': proof['id']})
        binding = self.lab.api('/bind', {**self.lab.key(), 'proof': proof['id']})
        wanted_pairs = [['A1', 'B1'], ['A1', 'B2'], ['A2', 'B1']]
        self.assertEqual(readback, proof)
        self.assertEqual(readback['pairs'], wanted_pairs)
        self.assertEqual(readback['left'], [{'label': 'A1', 'mm': 12}, {'label': 'A2', 'mm': 12}])
        self.assertEqual(binding['proof'], proof['id'])
        scenario('freeze_good', submitted, wanted_pairs, readback['pairs'], proof['id'], binding['proof'],
                 ['proof/edges.py', 'proof/pairings.py', 'proof/revisions.py', 'lesson/windows.py'],
                 '手列有向三对并去重排序，两个同位置的标签分别保留')

    def test_bad_proof(self):
        doc = sample()['proof']
        previous = self.lab.api('/freeze', doc)
        cases = [
            ([['A1', 'B3']], 'invalid_pair'),
            ([['A1', 'B1'], ['A1', 'B3']], 'invalid_pair'),
            ([['B1', 'A1']], 'invalid_pair'),
            ([], 'invalid_pair'),
        ]
        for pairs, error in cases:
            with self.subTest(pairs=pairs):
                result = self.lab.api('/freeze', {**doc, 'pairs': pairs}, status=400)
                self.assertEqual(result['error'], error)
        self.assertEqual(self.lab.count('proofs'), 1)
        self.assertEqual(self.lab.api('/proof', query={'id': previous['id']}), previous)

    def test_invalid_named_edge_inputs(self):
        doc = sample()['proof']
        for mutation in (
            {'label': '', 'mm': 12}, {'label': 'A2', 'mm': 12}, {'label': 'A1', 'mm': None},
            {'label': 'A1', 'mm': True}, {'label': 'A1', 'mm': 12.0}, {'label': 'A1', 'mm': '12'},
        ):
            with self.subTest(mutation=mutation):
                invalid = deepcopy(doc)
                invalid['left'][0] = mutation
                self.lab.api('/freeze', invalid, status=400)
        self.assertEqual(self.lab.count('proofs'), 0)

    def test_reopen_class(self):
        opening = sample()['open']
        original = self.lab.api('/open', opening)
        proof = self.lab.prepare()
        right = self.lab.issue('right')
        form = self.lab.workpage('right').forms['cut', 'B2']
        actual = self.lab.submit('right', form)
        conflict = self.lab.api('/open', {**opening, 'windows': ['another']}, status=409)
        self.assertEqual(conflict['error'], 'session_conflict')
        self.lab.stop_classroom()
        self.lab.stop_desk('right')
        self.lab.start_desk('right')
        self.lab.start_classroom()
        reopened = self.lab.api('/open', opening)
        self.assertEqual(reopened['entries'], original['entries'])
        self.assertEqual(reopened['windows'][0]['proof'], proof['id'])
        self.assertEqual(self.lab.prepare(), proof)
        self.assertEqual(self.lab.count('proofs'), 1)
        self.assertEqual(self.lab.issue('right')['grants'], right['grants'])
        self.assertEqual(self.lab.workpage('right').document(), actual)
        self.assertEqual(self.lab.submit('right', form), actual)
        self.assertEqual(self.lab.count('local_receipts', 'right'), 1)
