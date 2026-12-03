from unittest import TestCase

from tests.support import Lab, sample, scenario


class WorkbenchTests(TestCase):
    def setUp(self):
        lab = Lab()
        self.addCleanup(lab.stop)
        self.lab = lab.start()
        self.proof = self.lab.prepare()

    def issue_right_then_edit(self):
        issued = self.lab.issue('right')
        self.assertEqual({grant['choice'] for grant in issued['grants']}, {'B1', 'B2'})
        forms = self.lab.workpage('right').forms
        revision = self.lab.edit()
        self.assertEqual(revision['choices']['left'], {'A1': 'available', 'A2': 'pending'})
        return issued, forms

    def test_pending(self):
        self.lab.issue('right')
        old = self.lab.workpage('right').forms['cut', 'B2']
        revision = self.lab.edit()
        expected = {'A1': 'available', 'A2': 'pending'}
        self.assertEqual(revision['choices']['left'], expected)
        changed = self.lab.api('/edit', {**self.lab.key(), 'candidates': {'left': ['A1'], 'right': ['B9']}}, status=400)
        self.assertEqual(changed['error'], 'unknown_choice')
        self.assertEqual(self.lab.api('/issue', query=self.lab.key()), revision)
        left = self.lab.issue('left', 2)
        self.assertEqual([grant['choice'] for grant in left['grants']], ['A1'])
        controls = sorted(choice for operation, choice in self.lab.workpage('left').forms if operation == 'cut')
        self.assertEqual(controls, ['A1'])
        self.lab.stop_classroom()
        actual = self.lab.submit('right', old)
        self.assertEqual((actual['kind'], actual['choice']), ('actual', 'B2'))
        self.assertEqual(actual['grant_id'], old.fields['grant_id'])
        scenario('pending', {'right_held': ['B1', 'B2'], 'revision': sample()['revision']}, expected,
                 revision['choices']['left'], {'left_controls': ['A1'], 'offline_actual': 'B2'},
                 {'left_controls': controls, 'offline_actual': actual['choice']},
                 ['issue/grants.py', 'issue/revisions.py', 'cut/workbench.py', 'cut/choices.py'],
                 'A1 兼容 B1 和 B2，A2 只兼容 B1。换版后本地原 B2 操作仍获准')

    def test_uncertain_delivery_and_retry(self):
        self.lab.stop_desk('right')
        attempt = self.lab.issue('right')
        self.assertEqual([item['status'] for item in attempt['delivery']], ['unknown', 'unknown'])
        revision = self.lab.edit()
        self.assertEqual(revision['choices']['left'], {'A1': 'available', 'A2': 'pending'})
        self.assertEqual([item['choice'] for item in self.lab.issue('left', 2)['grants']], ['A1'])
        self.lab.start_desk('right')
        retried = self.lab.issue('right', 1)
        self.assertEqual(retried['grants'], attempt['grants'])
        self.assertTrue(all(item['status'] == 'delivered' for item in retried['delivery']))
        b2 = self.lab.workpage('right').forms['cut', 'B2']
        issued = next(grant for grant in attempt['grants'] if grant['choice'] == 'B2')
        self.assertEqual(b2.fields['grant_id'], issued['id'])
        actual = self.lab.submit('right', b2)
        self.assertEqual(self.lab.collect(actual)['issue']['choices']['left']['A2'], 'incompatible')

    def test_closed_first(self):
        issued, old = self.issue_right_then_edit()
        closed = self.lab.submit('right', old['close', 'B2'])
        self.assertEqual((closed['kind'], closed['choice']), ('closure', 'B2'))
        self.assertEqual(self.lab.submit('right', old['close', 'B2']), closed)
        denied = self.lab.submit('right', old['cut', 'B2'], status=409)
        self.assertEqual(denied['error'], 'option_closed')
        self.assertEqual(self.lab.api('/issue', query=self.lab.key())['choices']['left']['A2'], 'pending')
        self.assertEqual([g['choice'] for g in self.lab.issue('left', 2)['grants']], ['A1'])
        a1 = self.lab.workpage('left').forms['cut', 'A1']
        b1 = self.lab.submit('right', old['cut', 'B1'])
        updated = self.lab.collect(closed)
        self.assertEqual(updated['receipt'], closed)
        self.assertEqual(updated['issue']['choices']['left'], {'A1': 'available', 'A2': 'available'})
        self.assertEqual(self.lab.collect(closed), updated)
        replay = self.lab.issue('right', 1)
        self.assertEqual(replay['grants'], issued['grants'])
        self.assertEqual(self.lab.submit('right', old['cut', 'B2'], status=409)['error'], 'already_cut')
        left = self.lab.issue('left', 2)
        by_choice = {grant['choice']: grant for grant in left['grants']}
        self.assertEqual(by_choice['A1']['id'], a1.fields['grant_id'])
        a2 = self.lab.submit('left', self.lab.workpage('left').forms['cut', 'A2'])
        self.lab.collect(a2)
        self.lab.collect(b1)
        accepted = self.lab.pair(a2['id'], b1['id'])
        self.assertEqual(accepted['pair'], ['A2', 'B1'])
        self.assertEqual((accepted['left'], accepted['right']), (a2, b1))
        scenario('closed_first', {'closed': 'B2', 'withheld': True},
                 {'old_submit': 'option_closed', 'a2_after_reply': 'available'},
                 {'old_submit': denied['error'], 'a2_after_reply': updated['issue']['choices']['left']['A2']},
                 ['A2', 'B1'], accepted['pair'],
                 ['cut/forms.py', 'cut/choices.py', 'issue/replies.py', 'issue/revisions.py', 'join/assembly.py'],
                 '手工从 B1 与 B2 中去掉已闭止 B2，余下 B1 可配 A2，按两张原单核对')

    def test_replayed_delivery_cannot_reopen_closed_option(self):
        issued, old = self.issue_right_then_edit()
        closed = self.lab.submit('right', old['close', 'B2'])
        b2 = next(grant for grant in issued['grants'] if grant['choice'] == 'B2')
        self.lab.stop_desk('right')
        unavailable = self.lab.collect(closed, status=503)
        self.assertEqual(unavailable['error'], 'receipt_unavailable')
        self.assertEqual(self.lab.api('/issue', query=self.lab.key())['choices']['left']['A2'], 'pending')
        self.lab.start_desk('right')
        delivery = self.lab.api('/deliver', {'id': b2['id']})
        self.assertEqual(delivery['grant'], b2)
        self.assertEqual(delivery['delivery'][0]['status'], 'delivered')
        forms = self.lab.workpage('right').forms
        self.assertIn(('cut', 'B1'), forms)
        self.assertNotIn(('cut', 'B2'), forms)
        self.assertEqual(self.lab.submit('right', old['cut', 'B2'], status=409)['error'], 'option_closed')
        self.assertEqual(self.lab.submit('right', old['close', 'B2']), closed)

    def test_cut_first(self):
        _, old = self.issue_right_then_edit()
        b2 = self.lab.submit('right', old['cut', 'B2'])
        self.assertEqual((b2['choice'], b2['kind']), ('B2', 'actual'))
        self.assertEqual(self.lab.submit('right', old['close', 'B2']), b2)
        self.assertEqual(self.lab.submit('right', old['cut', 'B2']), b2)
        self.assertEqual(self.lab.workpage('right').document(), b2)
        self.assertEqual(self.lab.count('local_receipts', 'right'), 1)
        before = self.lab.api('/issue', query=self.lab.key())['choices']['left']['A2']
        self.assertEqual(before, 'pending')
        after = self.lab.collect(b2)
        self.assertEqual(after['issue']['choices']['left'], {'A1': 'available', 'A2': 'incompatible'})
        self.assertEqual(self.lab.collect(b2), after)
        self.assertEqual(self.lab.count('issue_replies'), 1)
        self.lab.issue('left', 2)
        forms = self.lab.workpage('left').forms
        self.assertNotIn(('cut', 'A2'), forms)
        a1 = self.lab.submit('left', forms['cut', 'A1'])
        self.lab.collect(a1)
        joined = self.lab.pair(a1['id'], b2['id'])
        self.assertEqual(joined['pair'], ['A1', 'B2'])
        self.assertEqual(joined['right'], b2)
        scenario('cut_first', {'actual': 'B2', 'withheld': True}, ['pending', 'incompatible'],
                 [before, after['issue']['choices']['left']['A2']], ['A1', 'B2'], joined['pair'],
                 ['cut/choices.py', 'cut/receipts.py', 'issue/replies.py', 'issue/revisions.py', 'join/assembly.py'],
                 'B2 实裁确认后只有 B2 能出现，按冻结三对手查 A1 可配，A2 不可配')
