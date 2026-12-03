"""先裁练习端到端核验：开办校验、申请选举、断连待核、接裁相容、验收留样与重开续办。"""
import http.client
import json
import time
from concurrent.futures import ThreadPoolExecutor
from unittest import TestCase

from tests.support import WorkPage, request, sample
from first_cut_lab import LinkedLab

KEY = {'session': 'weekend', 'window': 'w1'}
ALL_CANDIDATES = {'left': ['A1', 'A2'], 'right': ['B1', 'B2']}


def post(origin, path, payload, status=200):
    response = request(origin, path, payload)
    return response.expect(status).json()


def get(origin, path, query, status=200):
    response = request(origin, path, query=query)
    return response.expect(status).json()


class FirstCutBase(TestCase):
    def setUp(self):
        self.lab = LinkedLab()
        self.addCleanup(self.lab.stop)
        self.lab.start()
        self.fixture = sample()
        self.lab.api('/open', self.fixture['open'])
        self.proof = self.lab.api('/freeze', self.fixture['proof'])
        self.lab.api('/bind', {**KEY, 'proof': self.proof['id']})

    def open_practice(self, candidates=ALL_CANDIDATES, window='w1', status=200):
        return post(self.lab.classroom.origin, '/first/open',
                    {'session': 'weekend', 'window': window, 'candidates': candidates}, status)

    def desk_origin(self, side):
        return self.lab.desks[side].origin


class FirstCutOpenTests(FirstCutBase):
    def test_open_delivery_idempotency_and_fixed_candidates(self):
        opened = self.open_practice()
        self.assertEqual(opened['proof'], self.proof['id'])
        self.assertEqual(opened['candidates'], ALL_CANDIDATES)
        self.assertEqual(set(opened['entries']), {'left', 'right'})
        self.assertTrue(all(item['status'] == 'delivered' for item in opened['delivery']),
                        opened['delivery'])
        for side in ('left', 'right'):
            self.assertIn('/cut_page', opened['entries'][side])
            state = get(self.desk_origin(side), '/first/state', KEY)
            own = ALL_CANDIDATES[side]
            self.assertEqual(state['received_candidates'], own)
            self.assertEqual(state['candidates'], ALL_CANDIDATES)
            self.assertIsNone(state['permission'])
            page = request(self.desk_origin(side), '/cut_page', query=KEY, browser=True).expect(200).body
            self.assertIn('先裁练习', page)
            self.assertIn('/first/claim', page)
            for label in own:
                self.assertIn(label, page)
        # 同窗同候选重投原办件，两侧仍 delivered
        reopened = self.open_practice()
        self.assertEqual(reopened['candidates'], ALL_CANDIDATES)
        self.assertTrue(all(item['status'] == 'delivered' for item in reopened['delivery']))
        # 固定后改报 409
        changed = self.open_practice({'left': ['A1'], 'right': ['B1', 'B2']}, status=409)
        self.assertEqual(changed['error'], 'practice_fixed')
        # 未知裁口 400
        bad_label = self.open_practice({'left': ['A9'], 'right': ['B1', 'B2']}, status=400)
        self.assertEqual(bad_label['error'], 'unknown_choice')
        # 每项须有相容搭档：A2 只配 B1，右候选只留 B2 时 A2 无搭档 -> 409
        no_partner = self.open_practice({'left': ['A1', 'A2'], 'right': ['B2']}, status=409)
        self.assertEqual(no_partner['error'], 'no_compatible_partner')
        # 空侧 400
        self.open_practice({'left': [], 'right': ['B1']}, status=400)

    def test_unbound_window_rejected(self):
        self.lab.api('/open', {'session': 'plain', 'windows': ['u1'],
                               'desks': {'left': 'left', 'right': 'right'}})
        self.lab.api('/freeze', self.fixture['proof'])
        resp = request(self.lab.classroom.origin, '/first/open',
                       {'session': 'plain', 'window': 'u1', 'candidates': ALL_CANDIDATES})
        self.assertEqual(resp.status, 409)
        self.assertEqual(resp.json()['error'], 'unbound_window')

    def test_practice_window_cannot_use_ordinary_entries(self):
        self.open_practice()
        self.lab.api('/initialize_issue', {**KEY, 'candidates': self.fixture['initial']}, status=409)
        self.lab.api('/edit', {**KEY, 'candidates': self.fixture['revision']}, status=409)
        self.lab.api('/issue_page', {**KEY, 'desk': 'left', 'revision': 1}, status=409)
        # 普通领页直投桌端被拒
        grant = {'id': 'ordinary-grant-x', 'session': 'weekend', 'window': 'w1',
                 'desk': 'left', 'side': 'left', 'proof': self.proof['id'],
                 'revision': 1, 'choice': 'A1'}
        denied = post(self.desk_origin('left'), '/grants', {'grant': grant}, status=409)
        self.assertEqual(denied['error'], 'practice_window')
        # 普通 /choose 表单绕办被拒且不添实裁
        form = {'operation': 'cut', 'session': 'weekend', 'window': 'w1',
                'grant_id': 'ordinary-grant-x', 'choice': 'A1'}
        response = request(self.desk_origin('left'), '/choose', form, form=True)
        self.assertEqual(response.status, 409)
        self.assertIn('practice_window', response.body)
        self.assertEqual(self.lab.count('local_receipts', 'left'), 0)

    def test_malformed_json_and_unknown_request(self):
        self.open_practice()
        conn = http.client.HTTPConnection('127.0.0.1', self.lab.desks['left'].port, timeout=5)
        conn.request('POST', '/first/claim', body='{not-json',
                     headers={'Content-Type': 'application/json'})
        reply = conn.getresponse()
        self.assertEqual(reply.status, 400)
        reply.read()
        conn.close()
        missing = request(self.desk_origin('left'), '/first/request',
                          query={**KEY, 'request_id': 'ghost'})
        self.assertEqual(missing.status, 404)
        self.assertEqual(missing.json()['error'], 'unknown_request')

    def test_open_after_first_edition_plan_but_no_pages(self):
        # 老师可能先登记过普通首版（issue_plans），但从未发普通领页（issue_grants 为空）
        self.lab.api('/initialize_issue', {**KEY, 'candidates': self.fixture['initial']})
        opened = self.open_practice()
        self.assertEqual(opened['candidates'], ALL_CANDIDATES)
        self.assertTrue(all(item['status'] == 'delivered' for item in opened['delivery']))

    def test_unknown_delivery_then_reopen_after_desk_restart(self):
        self.lab.stop_desk('right')
        opened = self.open_practice()
        statuses = {item['side']: item['status'] for item in opened['delivery']}
        self.assertEqual(statuses['left'], 'delivered')
        self.assertEqual(statuses['right'], 'unknown')
        # 右桌重开原库后，同窗同候选重投补领成功
        self.lab.start_desk('right')
        reopened = self.open_practice()
        statuses = {item['side']: item['status'] for item in reopened['delivery']}
        self.assertEqual(statuses['right'], 'delivered')
        state = get(self.desk_origin('right'), '/first/state', KEY)
        self.assertEqual(state['received_candidates'], ['B1', 'B2'])

    def test_browser_forms_drive_claim_and_first_cut(self):
        self.open_practice()
        right = self.desk_origin('right')
        # 练习工作页能被既有 HTML 表单解析器读取（含隐藏的 operation/choice 判别字段）
        page = WorkPage(request(right, '/cut_page', query=KEY, browser=True).body)
        self.assertIn(('first_claim', ''), page.forms)
        # 与网页一致的 urlencoded 表单提交（含页面自带的判别字段与编号输入）
        claim_form = {'session': 'weekend', 'window': 'w1', 'operation': 'first_claim',
                      'choice': '', 'request_id': 'form-right-claim'}
        response = request(right, '/first/claim', claim_form, form=True)
        self.assertEqual(response.status, 200, response.body)
        claim_doc = WorkPage(response.body).document()
        self.assertEqual(claim_doc['first_side'], 'right')
        pid = claim_doc['permission_id']
        # 获准后工作页出现 B1/B2 的先裁表单
        page = WorkPage(request(right, '/cut_page', query=KEY, browser=True).body)
        self.assertIn(('first_cut', 'B2'), page.forms)
        cut_form = {'session': 'weekend', 'window': 'w1', 'operation': 'first_cut',
                    'choice': 'B2', 'request_id': 'form-right-cut-b2'}
        response = request(right, '/first/cut', cut_form, form=True)
        self.assertEqual(response.status, 200, response.body)
        cut_doc = WorkPage(response.body).document()
        self.assertEqual((cut_doc['kind'], cut_doc['choice']), ('actual', 'B2'))
        self.assertEqual(cut_doc['practice']['permission_id'], pid)
        # 同表单重交复领原单
        replay = WorkPage(request(right, '/first/cut', cut_form, form=True).body).document()
        self.assertEqual(replay['id'], cut_doc['id'])
        # 业务 409 经网页错误页仍展示 error 码
        bad_form = dict(cut_form, request_id='form-right-cut-b2', choice='B1')
        bad = request(right, '/first/cut', bad_form, form=True)
        self.assertEqual(bad.status, 409)
        self.assertIn('request_conflict', bad.body)

    def test_classroom_browser_open_form_renders_links(self):
        form = {'document': json.dumps(
            {'session': 'weekend', 'window': 'w1', 'candidates': ALL_CANDIDATES},
            ensure_ascii=False)}
        response = request(self.lab.classroom.origin, '/first/open', form, form=True)
        self.assertEqual(response.status, 200, response.body)
        self.assertIn('先裁练习已开办', response.body)
        self.assertIn('/cut_page?session=weekend&amp;window=w1', response.body)
        self.assertIn('delivered', response.body)


class MainSampleTests(FirstCutBase):
    def test_right_first_b2_left_follows_a1_with_partition_and_archive(self):
        opened = self.open_practice()
        self.assertTrue(all(item['status'] == 'delivered' for item in opened['delivery']))
        # 两桌领妥后教室台停机：申请、断连核对、实裁与接裁全部走桌间协调
        self.lab.stop_classroom()
        right = self.desk_origin('right')
        left = self.desk_origin('left')

        # 右桌凭请求号申请先裁，互通且无人争抢 -> 200 带许可号
        claim = post(right, '/first/claim', {**KEY, 'request_id': 'right-claim-1'})
        self.assertEqual(claim['status'], 'granted')
        self.assertEqual(claim['first_side'], 'right')
        pid = claim['permission_id']
        self.assertTrue(pid.startswith('perm-'))
        replay_claim = post(right, '/first/claim', {**KEY, 'request_id': 'right-claim-1'})
        self.assertEqual(replay_claim['permission_id'], pid)

        # 右桌先裁 B2，正式原单保留全部出处与练习角色
        cut = post(right, '/first/cut',
                   {**KEY, 'request_id': 'right-cut-b2', 'choice': 'B2'})
        self.assertEqual((cut['kind'], cut['choice']), ('actual', 'B2'))
        self.assertEqual(cut['desk'], 'right')
        self.assertEqual(cut['side'], 'right')
        self.assertEqual(cut['proof'], self.proof['id'])
        self.assertEqual(cut['practice']['role'], 'first')
        self.assertEqual(cut['practice']['permission_id'], pid)
        b2_id = cut['id']
        # 同号同参复领原单
        self.assertEqual(
            post(right, '/first/cut', {**KEY, 'request_id': 'right-cut-b2', 'choice': 'B2'})['id'],
            b2_id)
        # 同号改参 / 改作另一办理 -> 409，不添实裁
        self.assertEqual(post(right, '/first/cut',
                             {**KEY, 'request_id': 'right-cut-b2', 'choice': 'B1'},
                             status=409)['error'], 'request_conflict')
        self.assertEqual(post(right, '/first/claim',
                              {**KEY, 'request_id': 'right-cut-b2'}, status=409)['error'],
                         'request_kind_conflict')
        queried = get(right, '/first/request', {**KEY, 'request_id': 'right-cut-b2'})
        self.assertEqual(queried['receipt']['id'], b2_id)
        # 出片原单仍可经原 GET /receipt 读取，且保持原单字段（不含练习扩展）
        plain = get(right, '/receipt', {'id': b2_id})
        self.assertEqual(set(plain), {'id', 'kind', 'session', 'window', 'desk', 'side',
                                       'proof', 'revision', 'grant_id', 'choice'})
        self.assertEqual(plain['grant_id'], cut['grant_id'])
        self.assertEqual(self.lab.count('local_receipts', 'right'), 1)

        # 左桌断开经右中继的通信：核对待核，直接提交 A1 被拦下且不添实裁
        self.lab.links['right'].connect(False)
        pending = post(left, '/first/inspect',
                       {**KEY, 'first_receipt': b2_id}, status=202)
        self.assertEqual(pending['state'], 'pending')
        blocked = post(left, '/first/cut',
                       {**KEY, 'request_id': 'left-cut-a1-offline', 'choice': 'A1',
                        'first_receipt': b2_id}, status=409)
        self.assertEqual(blocked['error'], 'first_not_verified')
        self.assertEqual(self.lab.count('local_receipts', 'left'), 0)
        self.lab.links['right'].connect(True)

        # 恢复后凭 B2 正式首裁单核对：左桌只可接裁 A1
        inspected = post(left, '/first/inspect', {**KEY, 'first_receipt': b2_id})
        self.assertEqual(inspected['state'], 'verified')
        self.assertEqual(inspected['follow_candidates'], ['A1'])
        self.assertEqual(inspected['permission_id'], pid)
        self.assertEqual(inspected['first_side'], 'right')
        # 直接提交不相容 A2 -> 409
        incompatible = post(left, '/first/cut',
                            {**KEY, 'request_id': 'left-cut-a2', 'choice': 'A2',
                             'first_receipt': b2_id}, status=409)
        self.assertEqual(incompatible['error'], 'incompatible_choice')
        self.assertEqual(self.lab.count('local_receipts', 'left'), 0)
        # 接裁 A1 成功并可复领
        a1 = post(left, '/first/cut',
                  {**KEY, 'request_id': 'left-cut-a1', 'choice': 'A1',
                   'first_receipt': b2_id})
        self.assertEqual(a1['practice']['role'], 'follow')
        self.assertEqual(a1['practice']['first_receipt_id'], b2_id)
        self.assertEqual(a1['practice']['permission_id'], pid)
        a1_id = a1['id']
        self.assertEqual(
            post(left, '/first/cut',
                 {**KEY, 'request_id': 'left-cut-a1', 'choice': 'A1',
                  'first_receipt': b2_id})['id'], a1_id)
        self.assertEqual(self.lab.count('local_receipts', 'left'), 1)

        # 教室台恢复在线核收两张原单
        self.lab.start_classroom()
        collected_r = self.lab.collect(cut)
        self.assertEqual(collected_r['receipt']['id'], b2_id)
        collected_l = self.lab.collect(a1)
        self.assertEqual(collected_l['receipt']['id'], a1_id)
        practice_view = self.lab.api('/first/practice', query=KEY)
        self.assertEqual({link['receipt_id'] for link in practice_view['links']},
                         {a1_id, b2_id})
        self.assertEqual({link['permission_id'] for link in practice_view['links']}, {pid})

        # 原验收入口只为同一许可的两张承接原单签样
        record = self.lab.pair(a1_id, b2_id)
        self.assertEqual(record['pair'], ['A1', 'B2'])
        self.assertEqual(record['proof'], self.proof['id'])
        self.assertEqual((record['left']['id'], record['right']['id']), (a1_id, b2_id))
        self.assertEqual(record['practice']['permission_id'], pid)
        self.assertEqual(record['practice']['first_side'], 'right')
        self.assertEqual(record['practice']['first_receipt_id'], b2_id)
        self.assertEqual(record['practice']['first_receipt']['id'], b2_id)
        archive = self.lab.api('/archive', query={'id': record['id']})
        self.assertEqual(archive, record)
        # 重复验收返回原留样
        self.assertEqual(self.lab.pair(a1_id, b2_id), record)
        # 课内各窗验收后可收课
        closed = self.lab.api('/close', {'session': 'weekend'})
        self.assertTrue(closed['closed'])

        # 各台重开原库可续办查回
        self.lab.stop_classroom()
        self.lab.start_classroom()
        self.lab.stop_desk('left')
        self.lab.start_desk('left')
        self.lab.stop_desk('right')
        self.lab.start_desk('right')
        reopened_archive = self.lab.api('/archive', query={'id': record['id']})
        self.assertEqual(reopened_archive['practice']['permission_id'], pid)
        left_request = get(self.desk_origin('left'), '/first/request',
                           {**KEY, 'request_id': 'left-cut-a1'})
        self.assertEqual(left_request['receipt']['id'], a1_id)
        right_state = get(self.desk_origin('right'), '/first/state', KEY)
        self.assertEqual(right_state['actual']['id'], b2_id)
        left_state = get(self.desk_origin('left'), '/first/state', KEY)
        self.assertEqual(left_state['actual']['id'], a1_id)
        self.assertEqual(left_state['practice']['first_receipt_id'], b2_id)


class SoloLeftTests(FirstCutBase):
    def test_left_alone_first_cut_a1_both_right_candidates_follow(self):
        self.open_practice()
        left = self.desk_origin('left')
        right = self.desk_origin('right')
        claim = post(left, '/first/claim', {**KEY, 'request_id': 'left-solo-claim'})
        self.assertEqual(claim['first_side'], 'left')
        pid = claim['permission_id']
        a1 = post(left, '/first/cut', {**KEY, 'request_id': 'left-solo-cut-a1', 'choice': 'A1'})
        self.assertEqual(a1['practice']['role'], 'first')
        inspect = post(right, '/first/inspect', {**KEY, 'first_receipt': a1['id']})
        self.assertEqual(inspect['follow_candidates'], ['B1', 'B2'])
        b1 = post(right, '/first/cut',
                  {**KEY, 'request_id': 'right-follow-b1', 'choice': 'B1',
                   'first_receipt': a1['id']})
        self.assertEqual(b1['practice']['role'], 'follow')
        self.assertEqual(b1['practice']['permission_id'], pid)
        self.lab.collect(a1)
        self.lab.collect(b1)
        record = self.lab.pair(a1['id'], b1['id'])
        self.assertEqual(record['pair'], ['A1', 'B1'])
        self.assertEqual(record['practice']['first_side'], 'left')
        self.assertEqual(record['practice']['first_receipt_id'], a1['id'])
        self.assertEqual(self.lab.api('/archive', query={'id': record['id']}), record)


class CrossWindowTests(TestCase):
    def setUp(self):
        self.lab = LinkedLab()
        self.addCleanup(self.lab.stop)
        self.lab.start()
        self.fixture = sample()
        opening = {**self.fixture['open'], 'windows': ['w1', 'w2']}
        self.lab.api('/open', opening)
        self.proof = self.lab.api('/freeze', self.fixture['proof'])
        for window in ('w1', 'w2'):
            self.lab.api('/bind', {'session': 'weekend', 'window': window,
                                   'proof': self.proof['id']})
            post(self.lab.classroom.origin, '/first/open',
                 {'session': 'weekend', 'window': window, 'candidates': ALL_CANDIDATES})

    def desk_origin(self, side):
        return self.lab.desks[side].origin

    def test_borrowed_other_window_receipt_rejected(self):
        right = self.desk_origin('right')
        left = self.desk_origin('left')
        # w2：右桌独自先裁 B2（与 w1 共用右桌库，单号真实存在）
        post(right, '/first/claim', {'session': 'weekend', 'window': 'w2',
                                     'request_id': 'w2-right-claim'})
        w2_b2 = post(right, '/first/cut',
                     {'session': 'weekend', 'window': 'w2',
                      'request_id': 'w2-right-cut', 'choice': 'B2'})
        # w1：右桌先裁 B2
        post(right, '/first/claim', {**KEY, 'request_id': 'w1-right-claim'})
        w1_b2 = post(right, '/first/cut',
                     {**KEY, 'request_id': 'w1-right-cut', 'choice': 'B2'})
        # w1 左桌借用 w2 的右桌首裁单核对 -> 串窗 409
        borrowed = post(left, '/first/inspect',
                        {**KEY, 'first_receipt': w2_b2['id']}, status=409)
        self.assertEqual(borrowed['error'], 'cross_window')
        # 用借来的单号直接接裁也被挡，且左桌不添实裁
        borrowed_cut = post(left, '/first/cut',
                            {**KEY, 'request_id': 'w1-borrow-cut', 'choice': 'A1',
                             'first_receipt': w2_b2['id']}, status=409)
        self.assertEqual(borrowed_cut['error'], 'cross_window')
        self.assertEqual(self.lab.count('local_receipts', 'left'), 0)
        # w1 正规路线仍可完成
        inspected = post(left, '/first/inspect', {**KEY, 'first_receipt': w1_b2['id']})
        self.assertEqual(inspected['follow_candidates'], ['A1'])
        w1_a1 = post(left, '/first/cut',
                     {**KEY, 'request_id': 'w1-left-cut-a1', 'choice': 'A1',
                      'first_receipt': w1_b2['id']})
        self.lab.collect(w1_b2)
        self.lab.collect(w1_a1)
        record = self.lab.pair(w1_a1['id'], w1_b2['id'])
        self.assertEqual(record['window'], 'w1')
        self.assertEqual(record['practice']['permission_id'],
                         w1_b2['practice']['permission_id'])
        # w2 的许可与 w1 不同
        self.assertNotEqual(w2_b2['practice']['permission_id'],
                            w1_b2['practice']['permission_id'])


class ContentionTests(FirstCutBase):
    def test_simultaneous_claims_loss_then_retry_one_permission(self):
        self.open_practice()
        left = self.desk_origin('left')
        right = self.desk_origin('right')
        shot = self.lab.links['right'].drop_next('after', 'POST', '/first/peer/sync')
        outcomes = {}

        def claim(side, rid):
            response = request(self.desk_origin(side), '/first/claim', {**KEY, 'request_id': rid})
            outcomes[side] = (response.status, response.json())

        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(claim, 'left', 'race-L'),
                       pool.submit(claim, 'right', 'race-R')]
            for future in futures:
                future.result()
        self.assertTrue(shot.hit.wait(3), '夹具未在桌间响应边界触发')
        self.assertEqual(shot.upstream_status, 200)
        # 争抢期间整窗仍只有确定性的一份许可；失答方为待核 202
        first_round = dict(outcomes)
        self.assertTrue(any(status == 202 for status, _ in first_round.values()),
                        f'应存在失答待核：{first_round}')
        # 完全断开两桌再恢复，模拟“响应发回前断开”后的续办
        self.lab.links['left'].connect(False)
        self.lab.links['right'].connect(False)
        time.sleep(0.1)
        self.lab.links['left'].connect(True)
        self.lab.links['right'].connect(True)

        retry = {}
        for side, rid in (('left', 'race-L'), ('right', 'race-R')):
            response = request(self.desk_origin(side), '/first/claim', {**KEY, 'request_id': rid})
            retry[side] = (response.status, response.json())
        granted_sides = [side for side, (status, body) in retry.items()
                         if status == 200 and body.get('permission_id')]
        denied_sides = [side for side, (status, _) in retry.items() if status == 409]
        self.assertEqual(len(granted_sides), 1, retry)
        self.assertEqual(len(denied_sides), 1, retry)
        winner = granted_sides[0]
        loser = denied_sides[0]
        pid = retry[winner][1]['permission_id']
        self.assertEqual(retry[loser][1].get('permission_id'), pid)
        self.assertEqual(retry[loser][1].get('error'), 'claim_lost')
        self.assertEqual(retry[winner][1].get('error'), None)
        state_w = get(self.desk_origin(winner), '/first/state', KEY)
        state_l = get(self.desk_origin(loser), '/first/state', KEY)
        self.assertEqual(state_w['permission']['permission_id'], pid)
        self.assertEqual(state_l['permission']['permission_id'], pid)

        # 断开另一桌（落选桌中继），获准桌仍可从候选实裁并同号复领
        self.lab.links[loser].connect(False)
        winner_choice = 'A1' if winner == 'left' else 'B2'
        cut = post(self.desk_origin(winner), '/first/cut',
                   {**KEY, 'request_id': f'winner-cut-{winner}', 'choice': winner_choice})
        self.assertEqual(cut['practice']['permission_id'], pid)
        replay = post(self.desk_origin(winner), '/first/cut',
                      {**KEY, 'request_id': f'winner-cut-{winner}', 'choice': winner_choice})
        self.assertEqual(replay['id'], cut['id'])
        self.lab.links[loser].connect(True)

        # 落选桌核到获准桌的正式首裁单后接裁一个相容搭档
        inspect = post(self.desk_origin(loser), '/first/inspect',
                       {**KEY, 'first_receipt': cut['id']})
        self.assertTrue(inspect['follow_candidates'])
        follow_choice = inspect['follow_candidates'][0]
        follow = post(self.desk_origin(loser), '/first/cut',
                      {**KEY, 'request_id': f'loser-cut-{loser}', 'choice': follow_choice,
                       'first_receipt': cut['id']})
        self.assertEqual(follow['practice']['permission_id'], pid)
        self.assertEqual(follow['practice']['first_receipt_id'], cut['id'])
        self.assertEqual(self.lab.count('local_receipts', 'left'), 1)
        self.assertEqual(self.lab.count('local_receipts', 'right'), 1)

        self.lab.collect(cut)
        self.lab.collect(follow)
        left_id = cut['id'] if winner == 'left' else follow['id']
        right_id = cut['id'] if winner == 'right' else follow['id']
        record = self.lab.pair(left_id, right_id)
        self.assertEqual(record['practice']['permission_id'], pid)
        self.assertEqual(record['practice']['first_side'], winner)
        self.assertEqual(record['practice']['first_receipt_id'], cut['id'])
        self.assertEqual(self.lab.api('/archive', query={'id': record['id']})['id'], record['id'])
