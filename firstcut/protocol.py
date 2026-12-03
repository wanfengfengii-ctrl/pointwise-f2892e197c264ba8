"""先裁练习的纯业务约定：候选核对、相容搭档、许可选举与幂等参数。

两桌各自持有独立的桌库，桌间通过教室台登记的可信环回地址（演练中是可注入
断连的中继）交换申请。许可号由获胜申请的具名记录确定性派生，因此断连恢复后
两桌重投原号都能核回同一份许可，全窗至多一份有效许可。
"""
import hashlib
import json

from paper_core import require, text

SIDES = ('left', 'right')
SIDE_ORDER = {'left': 0, 'right': 1}

CLAIM = 'claim'
CUT = 'cut'
ROLE_FIRST = 'first'
ROLE_FOLLOW = 'follow'

STATUS_GRANTED = 'granted'
STATUS_PENDING = 'pending'
STATUS_DENIED = 'denied'
STATUS_DONE = 'done'


def canonical_candidates(candidates):
    """把每侧候选规范化为排序后的具名裁口集合；两侧均须非空。"""
    require(isinstance(candidates, dict), 400, 'invalid_candidates', '候选须为左右候选对象')
    require(set(candidates.keys()) == {'left', 'right'},
            400, 'invalid_candidates', '候选须同时提供 left 与 right 数组')
    normalized = {}
    for side in SIDES:
        choices = candidates[side]
        require(isinstance(choices, list), 400, 'invalid_choices', f'{side} 候选须为数组')
        labels = [text(choice, '候选裁口') for choice in choices]
        require(labels, 400, 'empty_candidates', f'{side} 侧候选至少需要一个裁口')
        normalized[side] = sorted(set(labels))
    return normalized


def validate_practice_candidates(proof, candidates):
    """候选须是本侧冻结裁口，且每项在对侧候选中至少有一个冻结表确认的搭档。"""
    normalized = canonical_candidates(candidates)
    for side in SIDES:
        labels = proof.pattern.labels(side)
        for choice in normalized[side]:
            require(choice in labels, 400, 'unknown_choice',
                    f'候选 {choice} 不是冻结稿的{("左" if side == "left" else "右")}侧裁口')
    for side, other in (('left', 'right'), ('right', 'left')):
        opposite = set(normalized[other])
        for choice in normalized[side]:
            partners = proof.table.partners(side, choice) & opposite
            require(bool(partners), 409, 'no_compatible_partner',
                    f'候选 {choice} 在对侧候选中没有经冻结配对表确认的相容搭档')
    return normalized


def candidates_payload(candidates):
    return json.dumps(candidates, ensure_ascii=False, sort_keys=True)


def parse_candidates(document):
    value = json.loads(document) if isinstance(document, str) else document
    require(isinstance(value, dict), 400, 'invalid_candidates', '候选记录格式错误')
    return {side: list(value[side]) for side in SIDES}


def elect_winner(claims):
    """对已知申请集合做确定性选举：侧别次序在先，请求号与桌名依次兜底。"""
    records = []
    for claim in claims:
        side = claim.get('side')
        request_id = claim.get('request_id')
        desk = claim.get('desk', '')
        require(side in SIDES and isinstance(request_id, str) and request_id,
                400, 'invalid_claim', '桌间申请记录格式错误')
        records.append({'request_id': request_id, 'side': side, 'desk': desk})
    require(records, 400, 'invalid_claim', '至少需要一条先裁申请')
    return min(records, key=lambda item: (SIDE_ORDER[item['side']], item['request_id'], item['desk']))


def permission_id(session, window, winner):
    raw = f'{session}\x1f{window}\x1f{winner["side"]}\x1f{winner["request_id"]}'
    digest = hashlib.sha256(raw.encode('utf-8')).hexdigest()[:20]
    return 'perm-' + digest


def permission_document(session, window, winner):
    return {
        'permission_id': permission_id(session, window, winner),
        'session': session,
        'window': window,
        'first_side': winner['side'],
        'winner_request_id': winner['request_id'],
        'winner_desk': winner.get('desk', ''),
    }


def compatible_follow_choices(table, own_side, first_side, first_choice, own_candidates):
    """首裁实际裁口确定后，本桌固定候选中可接裁的裁口。"""
    partners = table.partners(first_side, first_choice)
    return sorted(set(own_candidates) & partners)


def cut_params(choice, first_receipt):
    return {'choice': choice, 'first_receipt': first_receipt or None}


def canonical_params(params):
    return json.dumps(params, ensure_ascii=False, sort_keys=True, separators=(',', ':'))
