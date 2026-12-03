"""教室台的先裁练习开办、练习回报核收与凭同一许可的验收签样。

教室台只在开办时投递固定候选与对桌协调地址，并在恢复后核收两张正式原单；
许可选举与先裁/接裁链发生在两桌之间。验收时教室台依据冻结配对表、两张实裁单
以及桌端回报附带的练习承接链，确认两张原单属于同一份许可且首尾相接。
"""
import json
from uuid import uuid4

from cut.receipts import DeskReceipt
from join.archive import ArchiveView, AssemblyRecord, archive, read_window_acceptance
from join.compatibility import verify_fit
from join.intake import ActualPair
from lesson.desks import desk_side
from lesson.windows import get_window
from paper_core import (Problem, dump, fields, remote_json, require, text, url)
from firstcut.protocol import validate_practice_candidates

FIRST_SCHEMA = '''
    CREATE TABLE IF NOT EXISTS first_practices (
        session TEXT NOT NULL, window TEXT NOT NULL,
        proof TEXT NOT NULL, candidates TEXT NOT NULL,
        created_at TEXT NOT NULL DEFAULT (datetime('now')),
        PRIMARY KEY (session, window),
        FOREIGN KEY (session, window) REFERENCES windows(session, window)
    );
    CREATE TABLE IF NOT EXISTS first_actuals (
        id TEXT PRIMARY KEY, session TEXT NOT NULL, window TEXT NOT NULL,
        desk TEXT NOT NULL, side TEXT NOT NULL, kind TEXT NOT NULL,
        choice TEXT NOT NULL, grant_id TEXT NOT NULL, document TEXT NOT NULL,
        UNIQUE (session, window, side),
        FOREIGN KEY (session, window) REFERENCES windows(session, window)
    );
    CREATE TABLE IF NOT EXISTS first_cut_links (
        receipt_id TEXT PRIMARY KEY, session TEXT NOT NULL, window TEXT NOT NULL,
        desk TEXT NOT NULL, side TEXT NOT NULL, request_id TEXT NOT NULL,
        permission_id TEXT NOT NULL, role TEXT NOT NULL CHECK(role IN ('first', 'follow')),
        first_receipt_id TEXT, choice TEXT NOT NULL, document TEXT NOT NULL
    );
'''


def read_practice_row(connection, session, window):
    row = connection.execute(
        'SELECT * FROM first_practices WHERE session = ? AND window = ?',
        (session, window)).fetchone()
    return dict(row) if row is not None else None


def provision_desk(origin, document):
    page = origin + url('/cut_page', session=document['session'], window=document['window'])
    try:
        acknowledgement = remote_json(origin, '/first/provision', document)
    except Problem as exc:
        return {'status': 'rejected', 'error': exc.code, 'message': str(exc), 'page': page}
    except OSError:
        return {'status': 'unknown', 'page': page}
    if not isinstance(acknowledgement, dict) or acknowledgement.get('ok') is not True:
        return {'status': 'unknown', 'page': page}
    return {'status': 'delivered', 'page': page, 'practice': True}


def open_practice(classroom, data):
    fields(data, ('session', 'window', 'candidates'))
    session = text(data['session'], '课次')
    window = text(data['window'], '拼窗')
    with classroom.db.transaction(write=True) as connection:
        window_record = get_window(connection, session, window)
        require(window_record.proof is not None, 409, 'unbound_window',
                '拼窗尚未绑定冻结稿，不能开办先裁练习')
        proof = classroom.proofs.read_frozen(connection, window_record.proof)
        candidates = validate_practice_candidates(proof, data['candidates'])
        existing = read_practice_row(connection, session, window)
        if existing is not None:
            require(json.loads(existing['candidates']) == candidates, 409, 'practice_fixed',
                    '该拼窗的练习候选已固定，改报候选返回 409')
        else:
            ordinary = connection.execute('''
                SELECT count(*) AS n FROM issue_grants
                WHERE session = ? AND window = ?
            ''', (session, window)).fetchone()['n']
            require(ordinary == 0, 409, 'ordinary_pages_exist',
                    '该拼窗已发普通领页，不能再开先裁练习')
            connection.execute('''
                INSERT INTO first_practices (session, window, proof, candidates)
                VALUES (?, ?, ?, ?)
            ''', (session, window, proof.id, dump(candidates)))
        desks = window_record.desks
        proof_pairs = proof.table.data()
    entries = {}
    delivery = []
    for side in ('left', 'right'):
        desk_name = desks[side]
        origin = classroom.origin(desk_name)
        other_side = 'right' if side == 'left' else 'left'
        peer_name = desks[other_side]
        peer_origin = classroom.origin(peer_name)
        document = {
            'session': session, 'window': window, 'proof': proof.id,
            'candidates': candidates, 'proof_pairs': proof_pairs,
            'desk': desk_name, 'side': side,
            'peer': {'desk': peer_name, 'side': other_side, 'origin': peer_origin},
        }
        result = provision_desk(origin, document)
        entries[side] = origin + url('/cut_page', session=session, window=window)
        delivery.append({'desk': desk_name, 'side': side, **result})
    return {
        'session': session, 'window': window, 'proof': proof.id,
        'candidates': candidates, 'entries': entries, 'delivery': delivery,
        'message': '先裁练习已开办；投递未确认到桌的一侧可按同候选重投开办补领',
    }


def practice_view(connection, session, window):
    practice = read_practice_row(connection, session, window)
    if practice is None:
        return None
    links = [dict(row) for row in connection.execute('''
        SELECT receipt_id, session, window, desk, side, request_id, permission_id,
               role, first_receipt_id, choice
        FROM first_cut_links WHERE session = ? AND window = ? ORDER BY rowid
    ''', (session, window))]
    assembly = connection.execute(
        'SELECT id, document FROM assemblies WHERE session = ? AND window = ?',
        (session, window)).fetchone()
    return {
        'session': session, 'window': window, 'proof': practice['proof'],
        'candidates': json.loads(practice['candidates']),
        'links': links,
        'assembly_id': assembly['id'] if assembly is not None else None,
        'archive': json.loads(assembly['document']) if assembly is not None else None,
    }


def collect_practice_receipt(classroom, connection, session, name, desk,
                             receipt_id, document, link_document):
    reply = DeskReceipt.from_data(document)
    window_record = get_window(connection, session, name)
    side = desk_side(connection, session, desk)
    practice = read_practice_row(connection, session, name)
    require(practice is not None, 409, 'not_practice_window', '该拼窗未开办先裁练习')
    require((reply.session, reply.window, reply.desk, reply.side, reply.proof)
            == (session, name, desk, side, practice['proof']),
            409, 'wrong_receipt_scope', '正式回报不属于本练习拼窗、桌次或冻结稿')
    require(reply.kind == 'actual', 409, 'not_actual', '闭止回报不能作为练习实裁单')
    require(isinstance(link_document, dict), 409, 'practice_link_invalid',
            '桌端练习承接链回包无法核对')
    require(link_document.get('receipt_id') == reply.id, 409, 'receipt_identity',
            '承接链与正式回报号不符')
    require((link_document.get('session'), link_document.get('window')) == (session, name),
            409, 'wrong_receipt_scope', '承接链串窗')
    require((link_document.get('desk'), link_document.get('side')) == (desk, side),
            409, 'wrong_receipt_scope', '承接链串桌')
    require(link_document.get('role') in ('first', 'follow'), 409, 'practice_link_invalid',
            '练习承接角色无效')
    require(isinstance(link_document.get('permission_id'), str)
            and link_document['permission_id'], 409, 'practice_link_invalid', '许可号缺失')
    require(link_document.get('choice') == reply.choice, 409, 'practice_link_conflict',
            '承接链裁口与正式实裁单不符')
    if link_document['role'] == 'follow':
        require(isinstance(link_document.get('first_receipt_id'), str)
                and link_document['first_receipt_id'],
                409, 'practice_link_invalid', '接裁单缺少所据首裁单号')
    encoded = dump(reply.data())
    previous = connection.execute(
        'SELECT document FROM first_actuals WHERE id = ?', (reply.id,)).fetchone()
    if previous is not None:
        require(previous['document'] == encoded, 409, 'receipt_conflict',
                '回报号已有不同内容')
    else:
        side_row = connection.execute('''
            SELECT id FROM first_actuals WHERE session = ? AND window = ? AND side = ?
        ''', (session, name, side)).fetchone()
        require(side_row is None, 409, 'actual_conflict',
                '本窗该侧已有另一张练习正式实裁单')
        connection.execute('''
            INSERT INTO first_actuals
                (id, session, window, desk, side, kind, choice, grant_id, document)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        ''', (reply.id, session, name, desk, side, reply.kind, reply.choice,
              reply.grant_id, encoded))
    connection.execute('''
        INSERT INTO first_cut_links
            (receipt_id, session, window, desk, side, request_id, permission_id,
             role, first_receipt_id, choice, document)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(receipt_id) DO UPDATE SET
            session = excluded.session, window = excluded.window, desk = excluded.desk,
            side = excluded.side, request_id = excluded.request_id,
            permission_id = excluded.permission_id, role = excluded.role,
            first_receipt_id = excluded.first_receipt_id, choice = excluded.choice,
            document = excluded.document
    ''', (reply.id, session, name, desk, side, link_document.get('request_id', ''),
          link_document['permission_id'], link_document['role'],
          link_document.get('first_receipt_id'), reply.choice, dump(link_document)))
    return {'receipt': reply.data(), 'practice': practice_view(connection, session, name)}


def load_practice_actual(connection, window_record, actual_id, side):
    row = connection.execute(
        'SELECT document FROM first_actuals WHERE id = ?', (actual_id,)).fetchone()
    require(row is not None, 404, 'missing_actual', '未收到指定练习实裁单')
    actual = DeskReceipt.from_data(json.loads(row['document']))
    require((actual.session, actual.window, actual.desk, actual.side, actual.proof)
            == (window_record.session, window_record.window,
                window_record.desks[side], side, window_record.proof),
            409, 'wrong_actual_scope', '实裁单的课次、拼窗、侧别或冻结稿不符')
    return actual


def assemble_practice(connection, proofs, session, name, left_id, right_id):
    window_record = get_window(connection, session, name)
    practice = read_practice_row(connection, session, name)
    require(practice is not None, 409, 'not_practice_window', '该拼窗未开办先裁练习')
    previous = read_window_acceptance(connection, session, name)
    if previous is not None:
        require((previous.left['id'], previous.right['id']) == (left_id, right_id),
                409, 'fixed_assembly', '该窗已有固定验收，只能按原两张实裁单签样')
        return archive(connection, previous.id)
    require(window_record.proof is not None, 409, 'unbound_window', '拼窗尚未绑定冻结稿')
    left_actual = load_practice_actual(connection, window_record, left_id, 'left')
    right_actual = load_practice_actual(connection, window_record, right_id, 'right')
    actuals = ActualPair(left_actual, right_actual)
    proof = proofs.read_frozen(connection, window_record.proof)
    pair = verify_fit(proof, actuals)

    link_rows = {}
    for receipt_id in (left_id, right_id):
        row = connection.execute(
            'SELECT * FROM first_cut_links WHERE receipt_id = ?', (receipt_id,)).fetchone()
        require(row is not None, 409, 'practice_link_missing',
                '实裁单没有练习承接链，不能凭先裁练习签样')
        link_rows[receipt_id] = dict(row)
    left_link, right_link = link_rows[left_id], link_rows[right_id]
    require(left_link['permission_id'] == right_link['permission_id'],
            409, 'permission_mismatch', '两张实裁单不属同一份先裁许可')
    by_role = {left_link['role']: left_link, right_link['role']: right_link}
    require(set(by_role) == {'first', 'follow'}, 409, 'practice_roles',
            '两张原单必须一张为先裁、一张为接裁')
    first_link = by_role['first']
    follow_link = by_role['follow']
    first_receipt_id = first_link['receipt_id']
    require(first_receipt_id in (left_id, right_id), 409, 'practice_chain',
            '先裁原单不在本次验收的两张单中')
    require(follow_link['first_receipt_id'] == first_receipt_id, 409, 'practice_chain',
            '接裁单所据首裁单与许可承接链不一致')
    first_actual = actuals.left if left_id == first_receipt_id else actuals.right
    follow_actual = actuals.right if right_id == follow_link['receipt_id'] else actuals.left
    require(first_actual.side == first_link['side'], 409, 'wrong_actual_scope',
            '先裁单侧别与承接链不符')
    require(follow_actual.side == follow_link['side'], 409, 'wrong_actual_scope',
            '接裁单侧别与承接链不符')

    record = AssemblyRecord('fit-' + uuid4().hex, session, name, window_record.proof,
                            list(pair), actuals.left.data(), actuals.right.data())
    practice_meta = {
        'permission_id': left_link['permission_id'],
        'permission': {'permission_id': left_link['permission_id'],
                       'first_side': first_link['side']},
        'first_side': first_link['side'],
        'first_cut_side': first_link['side'],
        'first_receipt_id': first_receipt_id,
        'first_cut_receipt_id': first_receipt_id,
        'first_receipt': first_actual.data(),
        'first_cut': first_actual.data(),
        'follow_receipt_id': follow_link['receipt_id'],
        'follow_cut_receipt_id': follow_link['receipt_id'],
        'follow_receipt': follow_actual.data(),
        'first_cut_request_id': first_link['request_id'],
        'follow_cut_request_id': follow_link['request_id'],
        'roles': {'left': left_link['role'], 'right': right_link['role']},
        'same_permission': True,
    }
    document = {**record.data(), 'practice': practice_meta}
    connection.execute('INSERT INTO assemblies (id, session, window, document) VALUES (?, ?, ?, ?)',
                       (record.id, session, name, dump(document)))
    return ArchiveView(record, practice_meta)
