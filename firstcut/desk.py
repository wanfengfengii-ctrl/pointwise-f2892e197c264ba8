"""裁桌端的先裁练习办件库。

每张桌库独立保存：固定练习候选、桌间申请记录、全窗唯一许可、首裁核对结论、
本桌正式实裁单与练习承接链。所有写状态在单个 SQLite 写事务内提交；桌间网络
协调只在事务外进行，失答一律落到待核，绝不臆造许可或实裁。
"""
import json

from cut.receipts import DeskReceipt, case_outcome, read_receipt, record_actual
from issue.grants import Grant
from paper_core import (Problem, dump, fields, loopback_origin, remote_json,
                        require, text, url)
from proof.pairings import PairTable
from firstcut.protocol import (CLAIM, CUT, ROLE_FIRST, ROLE_FOLLOW,
                                STATUS_DENIED, STATUS_DONE, STATUS_GRANTED,
                                STATUS_PENDING, canonical_candidates,
                                canonical_params, compatible_follow_choices,
                                cut_params, elect_winner, parse_candidates,
                                permission_document)

SCHEMA = '''
CREATE TABLE IF NOT EXISTS first_cases (
    session TEXT NOT NULL, window TEXT NOT NULL, proof TEXT NOT NULL,
    candidates TEXT NOT NULL, proof_pairs TEXT NOT NULL,
    desk TEXT NOT NULL, side TEXT NOT NULL,
    peer_desk TEXT NOT NULL, peer_side TEXT NOT NULL, peer_origin TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    PRIMARY KEY (session, window)
);
CREATE TABLE IF NOT EXISTS first_requests (
    request_id TEXT NOT NULL, session TEXT NOT NULL, window TEXT NOT NULL,
    desk TEXT NOT NULL, side TEXT NOT NULL,
    operation TEXT NOT NULL CHECK(operation IN ('claim', 'cut')),
    params TEXT NOT NULL, state TEXT NOT NULL,
    permission_id TEXT, receipt_id TEXT, result TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at TEXT NOT NULL DEFAULT (datetime('now')),
    PRIMARY KEY (session, window, request_id)
);
CREATE TABLE IF NOT EXISTS first_permissions (
    session TEXT NOT NULL, window TEXT NOT NULL,
    permission_id TEXT NOT NULL UNIQUE,
    first_side TEXT NOT NULL CHECK(first_side IN ('left', 'right')),
    winner_request_id TEXT NOT NULL, winner_desk TEXT NOT NULL,
    updated_at TEXT NOT NULL DEFAULT (datetime('now')),
    PRIMARY KEY (session, window)
);
CREATE TABLE IF NOT EXISTS first_remote_claims (
    session TEXT NOT NULL, window TEXT NOT NULL,
    from_desk TEXT NOT NULL, request_id TEXT NOT NULL, side TEXT NOT NULL,
    PRIMARY KEY (session, window, from_desk, request_id)
);
CREATE TABLE IF NOT EXISTS first_inspections (
    session TEXT NOT NULL, window TEXT NOT NULL, first_receipt TEXT NOT NULL,
    permission_id TEXT NOT NULL, first_side TEXT NOT NULL, first_choice TEXT NOT NULL,
    follow_candidates TEXT NOT NULL, document TEXT NOT NULL,
    updated_at TEXT NOT NULL DEFAULT (datetime('now')),
    PRIMARY KEY (session, window, first_receipt)
);
CREATE TABLE IF NOT EXISTS first_cut_links (
    receipt_id TEXT PRIMARY KEY, session TEXT NOT NULL, window TEXT NOT NULL,
    desk TEXT NOT NULL, side TEXT NOT NULL, request_id TEXT NOT NULL,
    permission_id TEXT NOT NULL,
    role TEXT NOT NULL CHECK(role IN ('first', 'follow')),
    first_receipt_id TEXT, choice TEXT NOT NULL
);
'''


def source_grant_id(session, window, side, choice):
    return f'first-source:{session}:{window}:{side}:{choice}'


def perm_view(row):
    if row is None:
        return None
    return {
        'permission_id': row['permission_id'],
        'session': row['session'],
        'window': row['window'],
        'first_side': row['first_side'],
        'first_cut_side': row['first_side'],
        'winner_request_id': row['winner_request_id'],
        'winner_desk': row['winner_desk'],
    }


def grant_payload(perm, request_id):
    if isinstance(perm, dict):
        view = perm
    elif isinstance(perm, str):
        view = {'permission_id': perm, 'first_side': None,
                'winner_request_id': None, 'winner_desk': None}
    else:
        view = perm_view(perm) or {'permission_id': None}
    return {
        'status': STATUS_GRANTED,
        'state': STATUS_GRANTED,
        'granted': True,
        'request_id': request_id,
        'permission_id': view.get('permission_id'),
        'permission': view,
        'first_side': view.get('first_side'),
        'message': '本桌已取得该拼窗的先裁许可',
    }


def pending_payload(request_id, session, window, reason, message):
    return {
        'status': STATUS_PENDING,
        'state': STATUS_PENDING,
        'granted': False,
        'request_id': request_id,
        'session': session,
        'window': window,
        'reason': reason,
        'message': message,
    }


def denied_payload(perm, request_id):
    payload = grant_payload(perm, request_id)
    payload.update({
        'status': STATUS_DENIED,
        'state': STATUS_DENIED,
        'granted': False,
        'reason': 'other_desk_granted',
        'error': 'claim_lost',
        'code': 'claim_lost',
        'message': '已确定另一桌获准本窗先裁，全窗至多一份有效许可',
    })
    return payload


class PracticeDesk:
    def __init__(self, db, desk, side):
        self.db = db
        self.desk = text(desk, '桌次')
        require(side in ('left', 'right'), 400, 'invalid_side', '工作台须指定左桌或右桌')
        self.side = side
        db.install(SCHEMA)

    # ------------------------------------------------------------ basics
    def _case_row(self, connection, session, window, required=True):
        row = connection.execute(
            'SELECT * FROM first_cases WHERE session = ? AND window = ?',
            (session, window)).fetchone()
        if required and row is None:
            raise Problem(404, 'unknown_first_case', '本桌尚未开通该拼窗的先裁练习')
        return dict(row) if row is not None else None

    def is_case(self, session, window):
        with self.db.transaction() as connection:
            return self._case_row(connection, session, window, required=False) is not None

    @staticmethod
    def _pair_table(case):
        pairs = json.loads(case['proof_pairs'])
        return PairTable(frozenset((a, b) for a, b in pairs))

    @staticmethod
    def _candidates(case):
        return parse_candidates(case['candidates'])

    @staticmethod
    def _perm_row(connection, session, window):
        row = connection.execute(
            'SELECT * FROM first_permissions WHERE session = ? AND window = ?',
            (session, window)).fetchone()
        return row

    def _all_known_claims(self, connection, session, window):
        claims = [
            {'request_id': row['request_id'], 'side': row['side'], 'desk': row['desk']}
            for row in connection.execute(
                'SELECT request_id, side, desk FROM first_requests '
                'WHERE session = ? AND window = ? AND operation = ?',
                (session, window, CLAIM))
        ]
        claims.extend(
            {'request_id': row['request_id'], 'side': row['side'], 'desk': row['from_desk']}
            for row in connection.execute(
                'SELECT request_id, side, from_desk FROM first_remote_claims '
                'WHERE session = ? AND window = ?', (session, window)))
        return claims

    def _merge_election(self, connection, session, window, election, claims=None):
        if claims:
            for claim in claims:
                connection.execute('''
                    INSERT OR IGNORE INTO first_remote_claims
                        (session, window, from_desk, request_id, side)
                    VALUES (?, ?, ?, ?, ?)
                ''', (session, window, claim['desk'], claim['request_id'], claim['side']))
        winner = {
            'request_id': election['winner_request_id'],
            'side': election['first_side'],
            'desk': election.get('winner_desk', ''),
        }
        canonical = permission_document(session, window, winner)
        connection.execute('''
            INSERT INTO first_permissions
                (session, window, permission_id, first_side, winner_request_id, winner_desk)
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(session, window) DO UPDATE SET
                permission_id = excluded.permission_id,
                first_side = excluded.first_side,
                winner_request_id = excluded.winner_request_id,
                winner_desk = excluded.winner_desk,
                updated_at = datetime('now')
        ''', (session, window, canonical['permission_id'], canonical['first_side'],
              canonical['winner_request_id'], canonical['winner_desk']))
        return canonical

    # ------------------------------------------------------------ provision
    def provision(self, data):
        fields(data, ('session', 'window', 'proof', 'candidates', 'desk', 'side',
                      'peer', 'proof_pairs'))
        session = text(data['session'], '课次')
        window = text(data['window'], '拼窗')
        proof = text(data['proof'], '冻结稿号')
        desk = text(data['desk'], '桌次')
        side = text(data['side'], '侧别')
        require((desk, side) == (self.desk, self.side), 409, 'wrong_desk',
                '练习投递属于另一桌或另一级侧别')
        peer = data['peer']
        require(isinstance(peer, dict), 400, 'invalid_provision', '缺少对桌协调信息')
        peer_desk = text(peer['desk'], '对桌桌次')
        peer_side = text(peer['side'], '对桌侧别')
        peer_origin = loopback_origin(text(peer['origin'], '对桌地址'))
        require(peer_side in ('left', 'right') and peer_side != side, 400,
                'invalid_provision', '对桌侧别错误')
        candidates = canonical_candidates(data['candidates'])
        pairs = data['proof_pairs']
        require(isinstance(pairs, list) and pairs, 400, 'invalid_provision', '冻结配对表缺失')
        pair_rows = []
        for entry in pairs:
            require(isinstance(entry, list) and len(entry) == 2, 400,
                    'invalid_provision', '配对须为左右裁口二元组')
            pair_rows.append([text(entry[0], '左裁口'), text(entry[1], '右裁口')])
        with self.db.transaction(write=True) as connection:
            existing = self._case_row(connection, session, window, required=False)
            if existing is not None:
                same = (existing['proof'] == proof
                        and json.loads(existing['candidates']) == candidates
                        and json.loads(existing['proof_pairs']) == pair_rows
                        and existing['peer_origin'] == peer_origin
                        and existing['peer_desk'] == peer_desk)
                require(same, 409, 'practice_conflict', '该拼窗练习固定内容与已收办件冲突')
            else:
                connection.execute('''
                    INSERT INTO first_cases
                        (session, window, proof, candidates, proof_pairs,
                         desk, side, peer_desk, peer_side, peer_origin)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ''', (session, window, proof, dump(candidates), dump(pair_rows),
                      self.desk, self.side, peer_desk, peer_side, peer_origin))
                connection.execute(
                    'INSERT OR IGNORE INTO local_cases (session, window, proof) VALUES (?, ?, ?)',
                    (session, window, proof))
            for choice in candidates[self.side]:
                self._ensure_source_grant(connection, session, window, proof, choice)
        return {'ok': True, 'provisioned': True, 'session': session, 'window': window,
                'desk': self.desk, 'side': self.side}

    def _ensure_source_grant(self, connection, session, window, proof, choice):
        gid = source_grant_id(session, window, self.side, choice)
        row = connection.execute('SELECT id FROM local_grants WHERE id = ?', (gid,)).fetchone()
        if row is not None:
            return Grant(**dict(connection.execute(
                'SELECT * FROM local_grants WHERE id = ?', (gid,)).fetchone()))
        clash = connection.execute('''
            SELECT id FROM local_grants
            WHERE session = ? AND window = ? AND revision = 1 AND choice = ?
        ''', (session, window, choice)).fetchone()
        require(clash is None, 409, 'grant_conflict', '候选裁口已存在不同领页出处')
        grant = Grant(gid, session, window, self.desk, self.side, proof, 1, choice)
        connection.execute('''
            INSERT INTO local_grants
                (id, session, window, desk, side, proof, revision, choice)
            VALUES (:id, :session, :window, :desk, :side, :proof, :revision, :choice)
        ''', grant.data())
        return grant

    def _source_grant(self, connection, case, choice):
        gid = source_grant_id(case['session'], case['window'], self.side, choice)
        row = connection.execute('SELECT * FROM local_grants WHERE id = ?', (gid,)).fetchone()
        if row is None:
            return self._ensure_source_grant(
                connection, case['session'], case['window'], case['proof'], choice)
        return Grant(**dict(row))

    # ------------------------------------------------------------ claim
    def claim(self, data):
        fields(data, ('session', 'window', 'request_id'), optional=('operation', 'choice'))
        session = text(data['session'], '课次')
        window = text(data['window'], '拼窗')
        rid = text(data['request_id'], '请求号')
        with self.db.transaction(write=True) as connection:
            case = self._case_row(connection, session, window)
            existing = connection.execute('''
                SELECT * FROM first_requests
                WHERE session = ? AND window = ? AND request_id = ?
            ''', (session, window, rid)).fetchone()
            if existing is not None:
                require(existing['operation'] == CLAIM, 409, 'request_kind_conflict',
                        '该请求号已用于实裁等另一类办理，不能改作先裁申请')
                require(json.loads(existing['params']) == {}, 409, 'request_conflict',
                        '同号申请参数不一致')
                if existing['state'] == STATUS_GRANTED and existing['permission_id']:
                    perm = self._perm_row(connection, session, window)
                    return 200, grant_payload(perm_view(perm) or existing['permission_id'], rid)
                if existing['state'] == STATUS_DENIED and existing['permission_id']:
                    perm = self._perm_row(connection, session, window)
                    return 409, denied_payload(
                        perm_view(perm) or existing['permission_id'], rid)
            else:
                connection.execute('''
                    INSERT INTO first_requests
                        (request_id, session, window, desk, side, operation, params, state)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ''', (rid, session, window, self.desk, self.side, CLAIM,
                      canonical_params({}), STATUS_PENDING))
            perm_row = self._perm_row(connection, session, window)
            local_claims = self._all_known_claims(connection, session, window)
            if perm_row is not None:
                perm = perm_view(perm_row)
                if perm['first_side'] == self.side:
                    connection.execute('''
                        UPDATE first_requests SET state = ?, permission_id = ?,
                            updated_at = datetime('now')
                        WHERE session = ? AND window = ? AND request_id = ?
                    ''', (STATUS_GRANTED, perm['permission_id'], session, window, rid))
                    return 200, grant_payload(perm, rid)
                connection.execute('''
                    UPDATE first_requests SET state = ?, permission_id = ?,
                        updated_at = datetime('now')
                    WHERE session = ? AND window = ? AND request_id = ?
                ''', (STATUS_DENIED, perm['permission_id'], session, window, rid))
                return 409, denied_payload(perm, rid)
        # 事务外与对桌协调
        payload_sync = {'session': session, 'window': window,
                        'claims': [c for c in local_claims if c['desk'] == self.desk]}
        if perm_row is not None:
            payload_sync['permission'] = perm_view(perm_row)
        try:
            election_reply = remote_json(case['peer_origin'], '/first/peer/sync', payload_sync)
        except Problem:
            return 202, pending_payload(
                rid, session, window, 'peer_unreachable',
                '桌间协调入口暂不可用，先裁结果待核；恢复互通后按原请求号重投')
        except OSError:
            return 202, pending_payload(
                rid, session, window, 'peer_unreachable',
                '桌间通信未确认，先裁结果待核；恢复互通后按原请求号重投')
        election = election_reply.get('election') if isinstance(election_reply, dict) else None
        require(isinstance(election, dict) and election.get('permission_id'),
                502, 'peer_protocol', '对桌先裁协调回包无法核对')
        gossip = election_reply.get('claims') if isinstance(election_reply, dict) else None
        with self.db.transaction(write=True) as connection:
            canonical = self._merge_election(connection, session, window, election, gossip)
            perm = perm_view(self._perm_row(connection, session, window))
            if perm['first_side'] == self.side:
                connection.execute('''
                    UPDATE first_requests SET state = ?, permission_id = ?,
                        updated_at = datetime('now')
                    WHERE session = ? AND window = ? AND request_id = ?
                ''', (STATUS_GRANTED, perm['permission_id'], session, window, rid))
                return 200, grant_payload(perm, rid)
            connection.execute('''
                UPDATE first_requests SET state = ?, permission_id = ?,
                    updated_at = datetime('now')
                WHERE session = ? AND window = ? AND request_id = ?
            ''', (STATUS_DENIED, perm['permission_id'], session, window, rid))
            return 409, denied_payload(perm, rid)

    def peer_sync(self, data):
        fields(data, ('session', 'window', 'claims'), optional=('permission',))
        session = text(data['session'], '课次')
        window = text(data['window'], '拼窗')
        raw_claims = data['claims']
        require(isinstance(raw_claims, list) and raw_claims, 400,
                'invalid_claim', '申请记录须为非空数组')
        with self.db.transaction(write=True) as connection:
            self._case_row(connection, session, window)
            for raw in raw_claims:
                require(isinstance(raw, dict), 400, 'invalid_claim', '申请记录格式错误')
                side = text(raw.get('side'), '申请侧别')
                require(side in ('left', 'right'), 400, 'invalid_claim', '申请侧别错误')
                request_id = text(raw.get('request_id'), '申请请求号')
                desk = text(raw.get('desk', 'peer'), '申请桌次')
                connection.execute('''
                    INSERT OR IGNORE INTO first_remote_claims
                        (session, window, from_desk, request_id, side)
                    VALUES (?, ?, ?, ?, ?)
                ''', (session, window, desk, request_id, side))
            incoming_perm = data.get('permission')
            if isinstance(incoming_perm, dict) and incoming_perm.get('winner_request_id'):
                winner_side = incoming_perm.get('first_side')
                require(winner_side in ('left', 'right'), 400,
                        'invalid_claim', '许可侧别错误')
                connection.execute('''
                    INSERT OR IGNORE INTO first_remote_claims
                        (session, window, from_desk, request_id, side)
                    VALUES (?, ?, ?, ?, ?)
                ''', (session, window, text(incoming_perm.get('winner_desk', 'peer'), '许可桌次'),
                      text(incoming_perm['winner_request_id'], '获胜请求号'), winner_side))
            claims = self._all_known_claims(connection, session, window)
            winner = elect_winner(claims)
            election = permission_document(session, window, winner)
            connection.execute('''
                INSERT INTO first_permissions
                    (session, window, permission_id, first_side, winner_request_id, winner_desk)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(session, window) DO UPDATE SET
                    permission_id = excluded.permission_id,
                    first_side = excluded.first_side,
                    winner_request_id = excluded.winner_request_id,
                    winner_desk = excluded.winner_desk,
                    updated_at = datetime('now')
            ''', (session, window, election['permission_id'], election['first_side'],
                  election['winner_request_id'], election['winner_desk']))
            return {'status': 'synced', 'election': election, 'claims': claims}

    # ------------------------------------------------------------ inspect
    def _fetch_peer_first(self, case, first_receipt):
        try:
            receipt_doc = remote_json(case['peer_origin'],
                                      url('/receipt', id=first_receipt))
        except Problem:
            raise
        except OSError as exc:
            raise _Pending('首裁单暂不可读') from exc
        try:
            link_doc = remote_json(case['peer_origin'],
                                   url('/first/link', id=first_receipt))
        except Problem as exc:
            if exc.status == 404:
                raise Problem(409, 'not_practice_first',
                              '该原单不是本练习窗登记的先裁练习原单') from exc
            raise
        except OSError as exc:
            raise _Pending('练习承接链暂不可读') from exc
        receipt = DeskReceipt.from_data(receipt_doc)
        require(isinstance(link_doc, dict), 409, 'first_link_invalid', '对桌承接链回包无法核对')
        require(link_doc.get('receipt_id') == receipt.id, 409, 'receipt_identity',
                '对桌返回的回报号与承接链不符')
        require((receipt.session, receipt.window) == (case['session'], case['window']),
                409, 'cross_window', '首裁单属于另一拼窗，不能作为本窗接裁依据')
        require((receipt.desk, receipt.side) == (case['peer_desk'], case['peer_side']),
                409, 'cross_desk', '首裁单属于另一桌或另一级侧别')
        require(receipt.proof == case['proof'], 409, 'proof_mismatch',
                '首裁单所据冻结稿与本练习不一致')
        require(receipt.kind == 'actual', 409, 'not_first_actual',
                '闭止结论不能作为首裁实裁单')
        require(link_doc.get('role') == ROLE_FIRST, 409, 'not_practice_first',
                '所核原单在本练习中不是先裁角色')
        require((link_doc.get('session'), link_doc.get('window'))
                == (case['session'], case['window']), 409, 'cross_window',
                '承接链属于另一拼窗')
        require((link_doc.get('desk'), link_doc.get('side'))
                == (case['peer_desk'], case['peer_side']), 409, 'cross_desk',
                '承接链属于另一桌')
        require(isinstance(link_doc.get('permission_id'), str)
                and link_doc['permission_id'], 409, 'bad_permission', '首裁许可号缺失')
        require(link_doc.get('choice') == receipt.choice, 409, 'link_conflict',
                '承接链裁口与正式实裁单不符')
        table = self._pair_table(case)
        candidates = self._candidates(case)
        follow = compatible_follow_choices(
            table, self.side, case['peer_side'], receipt.choice, candidates[self.side])
        return receipt, link_doc, follow

    def inspect(self, data):
        fields(data, ('session', 'window', 'first_receipt'), optional=('operation', 'choice'))
        session = text(data['session'], '课次')
        window = text(data['window'], '拼窗')
        first_receipt = text(data['first_receipt'], '对桌首裁单号')
        with self.db.transaction() as connection:
            case = self._case_row(connection, session, window)
        try:
            receipt, link, follow = self._fetch_peer_first(case, first_receipt)
        except _Pending as pending:
            return 202, pending_payload(
                first_receipt, session, window, 'first_receipt_unreadable',
                f'对桌正式首裁单暂不可读（{pending}），核对结果显示待核；恢复互通后重投核对')
        inspection_doc = {'receipt': receipt.data(), 'link': link, 'follow_candidates': follow}
        with self.db.transaction(write=True) as connection:
            connection.execute('''
                INSERT INTO first_inspections
                    (session, window, first_receipt, permission_id, first_side,
                     first_choice, follow_candidates, document)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(session, window, first_receipt) DO UPDATE SET
                    permission_id = excluded.permission_id,
                    first_side = excluded.first_side,
                    first_choice = excluded.first_choice,
                    follow_candidates = excluded.follow_candidates,
                    document = excluded.document,
                    updated_at = datetime('now')
            ''', (session, window, receipt.id, link['permission_id'], case['peer_side'],
                  receipt.choice, dump(follow), dump(inspection_doc)))
        reasons = [] if follow else [
            f'对桌首裁 {receipt.choice} 与本桌固定候选没有冻结配对表确认的相容搭档']
        payload = {
            'status': 'verified', 'state': 'verified', 'verified': True,
            'session': session, 'window': window,
            'first_receipt_id': receipt.id, 'first_receipt': receipt.data(),
            'first_choice': receipt.choice, 'first_side': case['peer_side'],
            'permission_id': link['permission_id'],
            'permission': {'permission_id': link['permission_id'],
                           'first_side': case['peer_side']},
            'follow_candidates': follow, 'available_follow': follow,
            'candidates': self._candidates(case), 'reasons': reasons,
            'message': '已核到同窗正式首裁单，可按下列相容候选接裁',
        }
        return 200, payload

    # ------------------------------------------------------------ cut
    def _verified_inspection(self, connection, session, window, first_receipt):
        row = connection.execute('''
            SELECT * FROM first_inspections
            WHERE session = ? AND window = ? AND first_receipt = ?
        ''', (session, window, first_receipt)).fetchone()
        return dict(row) if row is not None else None

    def cut(self, data):
        fields(data, ('session', 'window', 'request_id', 'choice'),
               optional=('first_receipt', 'operation'))
        session = text(data['session'], '课次')
        window = text(data['window'], '拼窗')
        rid = text(data['request_id'], '实裁请求号')
        choice = text(data['choice'], '实裁裁口')
        first_receipt = data.get('first_receipt')
        if first_receipt is not None:
            first_receipt = text(first_receipt, '接裁所据首裁单号')
        params = cut_params(choice, first_receipt)
        with self.db.transaction() as connection:
            case = self._case_row(connection, session, window)
            existing = connection.execute('''
                SELECT * FROM first_requests
                WHERE session = ? AND window = ? AND request_id = ?
            ''', (session, window, rid)).fetchone()
            if existing is not None:
                require(existing['operation'] == CUT, 409, 'request_kind_conflict',
                        '该请求号已用于先裁申请等另一类办理')
                require(json.loads(existing['params']) == params, 409, 'request_conflict',
                        '同号同参才能复领原单；改参或改作办理请使用新请求号')
                if existing['state'] == STATUS_DONE and existing['receipt_id']:
                    receipt = read_receipt(connection, existing['receipt_id'])
                    link = connection.execute(
                        'SELECT * FROM first_cut_links WHERE receipt_id = ?',
                        (receipt.id,)).fetchone()
                    return 200, self._cut_payload(receipt, link, rid, replay=True)
            perm_row = self._perm_row(connection, session, window)
            inspection = None
            if first_receipt is not None:
                inspection = self._verified_inspection(connection, session, window, first_receipt)
        candidates = self._candidates(case)
        require(choice in candidates[self.side], 409, 'candidate_not_fixed',
                '实裁裁口不在本桌固定练习候选中')
        verify = None
        if first_receipt is None:
            require(perm_row is not None and perm_row['first_side'] == self.side,
                    409, 'no_permission',
                    '本桌尚未取得本窗有效先裁许可：请先凭请求号申请先裁')
            permission_id = perm_row['permission_id']
            role = ROLE_FIRST
        else:
            if inspection is not None:
                follow = json.loads(inspection['follow_candidates'])
                permission_id = inspection['permission_id']
            else:
                try:
                    receipt, link, follow = self._fetch_peer_first(case, first_receipt)
                except _Pending as pending:
                    raise Problem(409, 'first_not_verified',
                                  f'首裁单暂不可读（{pending}），请先核对为待核后重投；本次不添实裁')
                verify = (receipt, link, follow)
                permission_id = link['permission_id']
            require(choice in follow, 409, 'incompatible_choice',
                    f'接裁裁口 {choice} 与首裁 {first_receipt} 不相容；'
                    f'当前可接裁候选为 {sorted(follow)}')
            role = ROLE_FOLLOW
        with self.db.transaction(write=True) as connection:
            raced = connection.execute('''
                SELECT * FROM first_requests
                WHERE session = ? AND window = ? AND request_id = ?
            ''', (session, window, rid)).fetchone()
            if raced is not None:
                require(raced['operation'] == CUT
                        and json.loads(raced['params']) == params,
                        409, 'request_conflict', '同号请求的办理内容冲突')
                if raced['state'] == STATUS_DONE and raced['receipt_id']:
                    receipt = read_receipt(connection, raced['receipt_id'])
                    link = connection.execute(
                        'SELECT * FROM first_cut_links WHERE receipt_id = ?',
                        (receipt.id,)).fetchone()
                    return 200, self._cut_payload(receipt, link, rid, replay=True)
            else:
                connection.execute('''
                    INSERT INTO first_requests
                        (request_id, session, window, desk, side, operation, params, state)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ''', (rid, session, window, self.desk, self.side, CUT,
                      canonical_params(params), STATUS_PENDING))
            actual, _closed = case_outcome(connection, session, window)
            require(actual is None, 409, 'already_cut',
                    '本桌在该拼窗已有正式实裁单，每桌在本练习窗仅可实裁一次')
            grant = self._source_grant(connection, case, choice)
            receipt = record_actual(connection, grant)
            connection.execute('''
                INSERT INTO first_cut_links
                    (receipt_id, session, window, desk, side, request_id,
                     permission_id, role, first_receipt_id, choice)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ''', (receipt.id, session, window, self.desk, self.side, rid,
                  permission_id, role, first_receipt, choice))
            if verify is not None:
                receipt_doc, link_doc, follow = verify
                connection.execute('''
                    INSERT INTO first_inspections
                        (session, window, first_receipt, permission_id, first_side,
                         first_choice, follow_candidates, document)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(session, window, first_receipt) DO UPDATE SET
                        permission_id = excluded.permission_id,
                        first_side = excluded.first_side,
                        first_choice = excluded.first_choice,
                        follow_candidates = excluded.follow_candidates,
                        document = excluded.document,
                        updated_at = datetime('now')
                ''', (session, window, first_receipt, permission_id, case['peer_side'],
                      receipt_doc.choice, dump(follow),
                      dump({'receipt': receipt_doc.data(), 'link': link_doc,
                            'follow_candidates': follow})))
            connection.execute('''
                UPDATE first_requests SET state = ?, receipt_id = ?,
                    result = ?, updated_at = datetime('now')
                WHERE session = ? AND window = ? AND request_id = ?
            ''', (STATUS_DONE, receipt.id, dump(receipt.data()), session, window, rid))
            link_row = connection.execute(
                'SELECT * FROM first_cut_links WHERE receipt_id = ?', (receipt.id,)).fetchone()
            return 200, self._cut_payload(receipt, link_row, rid, replay=False)

    @staticmethod
    def _cut_payload(receipt, link, rid, replay):
        data = receipt.data()
        link_dict = dict(link) if link is not None else None
        practice = {
            'permission_id': link_dict['permission_id'] if link_dict else None,
            'role': link_dict['role'] if link_dict else None,
            'first_side': None,
            'first_receipt_id': link_dict['first_receipt_id'] if link_dict else None,
            'first_cut_receipt_id': link_dict['first_receipt_id'] if link_dict else None,
            'request_id': link_dict['request_id'] if link_dict else rid,
            'cut_request_id': rid,
            'replayed': replay,
        }
        if link_dict is not None:
            if link_dict['role'] == ROLE_FIRST:
                practice['first_side'] = link_dict['side']
            else:
                practice['first_side'] = 'right' if link_dict['side'] == 'left' else 'left'
        data['request_id'] = rid
        data['practice'] = practice
        return data

    # ------------------------------------------------------------ queries
    def request_view(self, data):
        fields(data, ('session', 'window', 'request_id'))
        session = text(data['session'], '课次')
        window = text(data['window'], '拼窗')
        rid = text(data['request_id'], '请求号')
        with self.db.transaction() as connection:
            row = connection.execute('''
                SELECT * FROM first_requests
                WHERE session = ? AND window = ? AND request_id = ?
            ''', (session, window, rid)).fetchone()
            require(row is not None, 404, 'unknown_request', '未找到该桌端请求号')
            payload = {
                'request_id': rid, 'session': session, 'window': window,
                'desk': row['desk'], 'side': row['side'],
                'operation': row['operation'], 'state': row['state'],
                'permission_id': row['permission_id'],
                'params': json.loads(row['params']),
            }
            if row['state'] == STATUS_DONE and row['receipt_id']:
                receipt = read_receipt(connection, row['receipt_id'])
                link = connection.execute(
                    'SELECT * FROM first_cut_links WHERE receipt_id = ?',
                    (receipt.id,)).fetchone()
                payload['receipt'] = receipt.data()
                payload['original_order'] = receipt.data()
                payload['practice'] = dict(link) if link else None
            elif row['state'] == STATUS_PENDING:
                payload['status'] = STATUS_PENDING
                payload['message'] = '该请求结果待核，恢复互通后按原号重投可核回确定结果'
            elif row['state'] == STATUS_DENIED:
                payload['status'] = STATUS_DENIED
                payload['message'] = '已确定另一桌获准先裁'
            return payload

    def link_view(self, data):
        fields(data, ('id',))
        receipt_id = text(data['id'], '实裁单号')
        with self.db.transaction() as connection:
            row = connection.execute(
                'SELECT * FROM first_cut_links WHERE receipt_id = ?', (receipt_id,)).fetchone()
            require(row is not None, 404, 'unknown_first_link', '未找到该练习实裁的承接记录')
            return dict(row)

    def snapshot(self, session, window):
        with self.db.transaction() as connection:
            case = self._case_row(connection, session, window)
            candidates = self._candidates(case)
            perm_row = self._perm_row(connection, session, window)
            actual, _closed = case_outcome(connection, session, window)
            link_row = None
            if actual is not None:
                link_row = connection.execute(
                    'SELECT * FROM first_cut_links WHERE receipt_id = ?',
                    (actual.id,)).fetchone()
            inspections = [dict(row) for row in connection.execute('''
                SELECT first_receipt, permission_id, first_side, first_choice,
                       follow_candidates, updated_at
                FROM first_inspections WHERE session = ? AND window = ?
                ORDER BY updated_at, first_receipt
            ''', (session, window))]
            for item in inspections:
                item['follow_candidates'] = json.loads(item['follow_candidates'])
            received = [
                {'choice': row['choice'], 'grant_id': row['id'], 'revision': row['revision']}
                for row in connection.execute('''
                    SELECT id, choice, revision FROM local_grants
                    WHERE session = ? AND window = ? AND side = ? ORDER BY choice
                ''', (session, window, self.side))
            ]
            requests = [
                {'request_id': row['request_id'], 'operation': row['operation'],
                 'state': row['state'], 'permission_id': row['permission_id'],
                 'receipt_id': row['receipt_id']}
                for row in connection.execute('''
                    SELECT request_id, operation, state, permission_id, receipt_id
                    FROM first_requests WHERE session = ? AND window = ? ORDER BY rowid
                ''', (session, window))
            ]
        perm = perm_view(perm_row)
        latest_follow = inspections[-1]['follow_candidates'] if inspections else []
        if perm is None:
            first_reason = '本桌尚未取得许可：互通时可凭请求号申请先裁；失答会显示待核'
            can_first = False
        elif perm['first_side'] == self.side:
            first_reason = '本桌持有本窗唯一先裁许可，可断开对桌从固定候选实裁一次'
            can_first = actual is None
        else:
            first_reason = f"先裁许可属于{('左桌' if perm['first_side'] == 'left' else '右桌')}，本桌只能核到首裁单后接裁"
            can_first = False
        if not inspections:
            follow_reason = '尚未核到对桌同窗正式首裁单：请用 /first/inspect 核对首裁单号'
        elif not latest_follow:
            follow_reason = '已核到首裁单，但本桌固定候选中没有相容搭档'
        else:
            follow_reason = '可按下列相容候选接裁'
        practice_link = dict(link_row) if link_row is not None else None
        if practice_link is not None and practice_link.get('role') == ROLE_FOLLOW:
            practice_link['first_side'] = case['peer_side']
        elif practice_link is not None:
            practice_link['first_side'] = self.side
        return {
            'session': session, 'window': window, 'proof': case['proof'],
            'desk': self.desk, 'side': self.side,
            'peer': {'desk': case['peer_desk'], 'side': case['peer_side']},
            'candidates': candidates,
            'fixed_candidates': candidates,
            'received': received, 'received_candidates': [item['choice'] for item in received],
            'permission': perm, 'permission_id': perm['permission_id'] if perm else None,
            'first_eligibility': {
                'can_cut_first': bool(can_first), 'allowed': bool(can_first),
                'reason': first_reason, 'permission_id': perm['permission_id'] if perm else None,
            },
            'first': {'allowed': bool(can_first), 'reason': first_reason},
            'inspections': inspections,
            'follow_candidates': latest_follow,
            'available_follow': latest_follow,
            'follow_block_reason': follow_reason,
            'follow': {'candidates': latest_follow, 'reason': follow_reason,
                       'verified': bool(inspections)},
            'actual': actual.data() if actual is not None else None,
            'formal_actual': actual.data() if actual is not None else None,
            'practice': practice_link,
            'requests': requests,
        }


class _Pending(Exception):
    """内部信号：对桌回报暂时不可读，应显示待核而非失败。"""
