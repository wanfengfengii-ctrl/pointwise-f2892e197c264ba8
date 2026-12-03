"""先裁练习的真实业务演示：三个独立库 + 两个可注入断连/丢包的桌间中继。

运行：python3 -B -m tests.first_demo
退出码 0 表示全部业务断言通过，1 表示业务断言失败，2 表示环境或运行失败。
"""
import json
import sqlite3
import sys
from http.client import HTTPException

from tests.support import request, sample
from first_cut_lab import LinkedLab

KEY = {'session': 'weekend', 'window': 'w1'}
KEY2 = {'session': 'weekend', 'window': 'w2'}
CANDIDATES = {'left': ['A1', 'A2'], 'right': ['B1', 'B2']}


def call(origin, path, payload, status=200):
    response = request(origin, path, payload)
    if response.status != status:
        raise AssertionError(f'{path} 预期 {status}，实际 {response.status}：{response.body}')
    return response.json()


def query(origin, path, q, status=200):
    response = request(origin, path, query=q)
    if response.status != status:
        raise AssertionError(f'{path} 预期 {status}，实际 {response.status}：{response.body}')
    return response.json()


def bootstrap(lab, windows=('w1', 'w2')):
    fixture = sample()
    opening = {**fixture['open'], 'windows': list(windows)}
    lab.api('/open', opening)
    proof = lab.api('/freeze', fixture['proof'])
    for window in windows:
        lab.api('/bind', {'session': 'weekend', 'window': window, 'proof': proof['id']})
    return proof


def open_practice(lab, window='w1'):
    return call(lab.classroom.origin, '/first/open',
                {'session': 'weekend', 'window': window, 'candidates': CANDIDATES})


def main_route(lab, proof):
    """FIRST_CUT 样例主路线：右桌先裁 B2，左桌断连被拦，恢复后只可接裁 A1。"""
    opened = open_practice(lab, 'w1')
    if [item['status'] for item in opened['delivery']] != ['delivered', 'delivered']:
        raise AssertionError(f'两桌投递未全部确认：{opened["delivery"]}')
    right = lab.desks['right'].origin
    left = lab.desks['left'].origin

    claim = call(right, '/first/claim', {**KEY, 'request_id': 'demo-right-claim'})
    if claim['first_side'] != 'right' or not claim['permission_id'].startswith('perm-'):
        raise AssertionError(f'右桌先裁许可异常：{claim}')
    pid = claim['permission_id']

    b2 = call(right, '/first/cut',
              {**KEY, 'request_id': 'demo-right-cut-b2', 'choice': 'B2'})
    if (b2['kind'], b2['choice'], b2['practice']['role']) != ('actual', 'B2', 'first'):
        raise AssertionError(f'右桌首裁单异常：{b2}')
    b2_id = b2['id']
    if call(right, '/first/cut',
            {**KEY, 'request_id': 'demo-right-cut-b2', 'choice': 'B2'})['id'] != b2_id:
        raise AssertionError('同号同参没有复领原单')

    # 左桌与右桌之间的中继断开：核对待核，A1 实裁被拦且不添单
    lab.links['right'].connect(False)
    pending = call(left, '/first/inspect', {**KEY, 'first_receipt': b2_id}, status=202)
    if pending['state'] != 'pending':
        raise AssertionError(f'断连时应显示待核：{pending}')
    blocked = call(left, '/first/cut',
                   {**KEY, 'request_id': 'demo-left-a1-offline', 'choice': 'A1',
                    'first_receipt': b2_id}, status=409)
    if blocked['error'] != 'first_not_verified':
        raise AssertionError(f'断连接裁应被挡：{blocked}')
    lab.links['right'].connect(True)

    inspected = call(left, '/first/inspect', {**KEY, 'first_receipt': b2_id})
    if inspected['follow_candidates'] != ['A1']:
        raise AssertionError(f'B2 首裁后左桌只可接 A1：{inspected["follow_candidates"]}')
    call(left, '/first/cut',
         {**KEY, 'request_id': 'demo-left-a2', 'choice': 'A2', 'first_receipt': b2_id},
         status=409)
    a1 = call(left, '/first/cut',
              {**KEY, 'request_id': 'demo-left-cut-a1', 'choice': 'A1',
               'first_receipt': b2_id})
    if a1['practice']['first_receipt_id'] != b2_id or a1['practice']['permission_id'] != pid:
        raise AssertionError(f'左桌接裁链异常：{a1["practice"]}')
    a1_id = a1['id']

    collected_r = lab.collect(b2)
    collected_l = lab.collect(a1)
    if collected_r['receipt']['id'] != b2_id or collected_l['receipt']['id'] != a1_id:
        raise AssertionError('教室台核收两张原单失败')
    record = lab.pair(a1_id, b2_id)
    if record['pair'] != ['A1', 'B2'] or record['proof'] != proof['id']:
        raise AssertionError(f'验收配对异常：{record["pair"]}')
    practice_meta = record['practice']
    if (practice_meta['permission_id'], practice_meta['first_side'],
            practice_meta['first_receipt_id']) != (pid, 'right', b2_id):
        raise AssertionError(f'练习留样缺少许可/先裁侧/首裁单：{practice_meta}')
    archived = lab.api('/archive', query={'id': record['id']})
    if archived != record:
        raise AssertionError('按验收号查回的留样与签样不一致')
    return {
        '窗口': 'w1 右桌先裁 B2',
        '许可号': pid,
        '断连待核': pending['reason'],
        '断连提交A1': blocked['error'],
        '恢复后可接裁': inspected['follow_candidates'],
        '强提A2': 'incompatible_choice=409',
        '两张原单': [a1_id, b2_id],
        '留样配对': record['pair'],
        '留样练习链': {'permission_id': pid, 'first_side': 'right', 'first_receipt': b2_id},
        '验收号': record['id'],
    }


def solo_left_route(lab):
    """另开一窗 w2：左桌独自申请先裁并裁 A1，右桌两个候选都能接。"""
    open_practice(lab, 'w2')
    left = lab.desks['left'].origin
    right = lab.desks['right'].origin
    claim = call(left, '/first/claim', {**KEY2, 'request_id': 'demo-w2-left-claim'})
    if claim['first_side'] != 'left':
        raise AssertionError('w2 左桌独自申请应获准')
    pid = claim['permission_id']
    a1 = call(left, '/first/cut',
              {**KEY2, 'request_id': 'demo-w2-left-cut', 'choice': 'A1'})
    inspected = call(right, '/first/inspect', {**KEY2, 'first_receipt': a1['id']})
    if inspected['follow_candidates'] != ['B1', 'B2']:
        raise AssertionError(f'左 A1 首裁后右桌两个候选都应可接：{inspected["follow_candidates"]}')
    b2 = call(right, '/first/cut',
              {**KEY2, 'request_id': 'demo-w2-right-cut-b2', 'choice': 'B2',
               'first_receipt': a1['id']})
    lab.collect(a1, 'w2')
    lab.collect(b2, 'w2')
    record = lab.pair(a1['id'], b2['id'], 'w2')
    if record['pair'] != ['A1', 'B2'] or record['practice']['first_side'] != 'left':
        raise AssertionError(f'w2 验收异常：{record}')
    return {'窗口': 'w2 左桌独自先裁 A1', '许可号': pid,
            '右桌可接候选': inspected['follow_candidates'],
            '留样配对': record['pair'], '验收号': record['id']}


def contention_route(lab):
    """两桌同时申请、成功回包丢失：恢复重投只核出一份许可，获准桌断网实裁。"""
    # 第三个练习窗 w3 需要先在开课清单内；这里复用 w1 已办结会冲突，故新开课次
    session = 'race-class'
    lab.api('/open', {'session': session, 'windows': ['w3'],
                      'desks': {'left': 'left', 'right': 'right'}})
    proof = lab.api('/freeze', sample()['proof'])
    lab.api('/bind', {'session': session, 'window': 'w3', 'proof': proof['id']})
    call(lab.classroom.origin, '/first/open',
         {'session': session, 'window': 'w3', 'candidates': CANDIDATES})
    key3 = {'session': session, 'window': 'w3'}
    shot = lab.links['right'].drop_next('after', 'POST', '/first/peer/sync')
    outcomes = {}

    def claim(side, rid):
        response = request(lab.desks[side].origin, '/first/claim', {**key3, 'request_id': rid})
        outcomes[side] = (response.status, response.json())

    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(lambda args: claim(*args),
                      [('left', 'race-demo-L'), ('right', 'race-demo-R')]))
    if not shot.hit.wait(3) or shot.upstream_status != 200:
        raise AssertionError('丢包夹具未在预期边界触发')
    lab.links['left'].connect(False)
    lab.links['right'].connect(False)
    lab.links['left'].connect(True)
    lab.links['right'].connect(True)
    retry = {}
    for side, rid in (('left', 'race-demo-L'), ('right', 'race-demo-R')):
        response = request(lab.desks[side].origin, '/first/claim', {**key3, 'request_id': rid})
        retry[side] = (response.status, response.json())
    granted = [side for side, (status, body) in retry.items()
               if status == 200 and body.get('status') == 'granted']
    if len(granted) != 1:
        raise AssertionError(f'恢复后应只有一桌获准：{retry}')
    winner = granted[0]
    loser = 'right' if winner == 'left' else 'left'
    pid = retry[winner][1]['permission_id']
    loser_body = query(lab.desks[loser].origin, '/first/state', key3)
    if loser_body['permission']['permission_id'] != pid:
        raise AssertionError('落选桌未核回同一份许可')
    lab.links[loser].connect(False)
    choice = 'A1' if winner == 'left' else 'B2'
    cut = call(lab.desks[winner].origin, '/first/cut',
               {**key3, 'request_id': 'race-demo-cut', 'choice': choice})
    if cut['practice']['permission_id'] != pid:
        raise AssertionError('获准桌实裁未绑定唯一许可')
    lab.links[loser].connect(True)
    inspected = call(lab.desks[loser].origin, '/first/inspect',
                     {**key3, 'first_receipt': cut['id']})
    follow = inspected['follow_candidates'][0]
    follow_cut = call(lab.desks[loser].origin, '/first/cut',
                      {**key3, 'request_id': 'race-demo-follow', 'choice': follow,
                       'first_receipt': cut['id']})
    # 教室台按课次键核收两张原单
    for receipt, desk in ((cut, winner), (follow_cut, loser)):
        resp = request(lab.classroom.origin, '/receipt',
                       {**key3, 'desk': desk, 'id': receipt['id']})
        if resp.status != 200:
            raise AssertionError(f'race 核收失败：{resp.status} {resp.body}')
    left_id = cut['id'] if winner == 'left' else follow_cut['id']
    right_id = cut['id'] if winner == 'right' else follow_cut['id']
    record = lab.api('/assemble', {**key3, 'left': left_id, 'right': right_id})
    if record['practice']['permission_id'] != pid:
        raise AssertionError('争抢窗验收未绑定同一许可')
    return {'场景': '同时申请+回包丢失+重投收敛', '唯一许可号': pid,
            '获准桌': winner, '先裁选择': choice, '落选桌接裁': follow,
            '丢包触发点': {'hit': shot.hit.is_set(), 'upstream_status': shot.upstream_status},
            '留样配对': record['pair'], '验收号': record['id']}


def run_practice():
    lab = LinkedLab()
    try:
        lab.start()
        proof = bootstrap(lab)
        result = {
            'main_right_first': main_route(lab, proof),
            'solo_left': solo_left_route(lab),
            'contention': contention_route(lab),
        }
        # 原库重开后查回练习留样
        lab.stop_classroom()
        lab.start_classroom()
        archive_id = result['main_right_first']['验收号']
        again = lab.api('/archive', query={'id': archive_id})
        if again['practice']['permission_id'] != result['main_right_first']['许可号']:
            raise AssertionError('教室台重开后练习留样未能查回')
        result['重开查回'] = {'archive': archive_id, 'permission_id': again['practice']['permission_id']}
        return result
    finally:
        lab.stop()


def main():
    try:
        result = run_practice()
    except AssertionError as exc:
        print(f'练习演示业务检查失败：{exc}', file=sys.stderr)
        return 1
    except (OSError, HTTPException, sqlite3.Error, RuntimeError) as exc:
        print(f'练习演示环境或运行失败：{exc}', file=sys.stderr)
        return 2
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
