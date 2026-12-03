import json
from dataclasses import dataclass

from cut.receipts import DeskReceipt
from lesson.desks import desk_side
from paper_core import dump, require


ACTUAL_SCHEMA = '''
    CREATE TABLE IF NOT EXISTS assembly_actuals (
        id TEXT PRIMARY KEY REFERENCES issue_replies(id), session TEXT NOT NULL, window TEXT NOT NULL,
        desk TEXT NOT NULL, side TEXT NOT NULL, document TEXT NOT NULL,
        UNIQUE (session, window, side),
        FOREIGN KEY (session, window) REFERENCES windows(session, window)
    );
'''


@dataclass(frozen=True)
class ActualPair:
    left: DeskReceipt
    right: DeskReceipt


def receive_actual(connection, reply):
    require(reply.kind == 'actual', 409, 'not_actual', '闭止回报不能作为实裁单')
    document = dump(reply.data())
    verified = connection.execute('SELECT document FROM issue_replies WHERE id = ?', (reply.id,)).fetchone()
    require(verified is not None and verified['document'] == document,
            409, 'unverified_actual', '实裁单出处尚未核实')
    side = desk_side(connection, reply.session, reply.desk)
    require(reply.side == side, 409, 'wrong_actual_side', '实裁侧别不符')
    row = connection.execute('''
        SELECT document FROM assembly_actuals WHERE session = ? AND window = ? AND side = ?
    ''', (reply.session, reply.window, side)).fetchone()
    if row is not None:
        require(row['document'] == document, 409, 'actual_conflict', '本窗该侧已有另一张实裁单')
        return reply
    connection.execute('INSERT INTO assembly_actuals VALUES (?, ?, ?, ?, ?, ?)',
                       (reply.id, reply.session, reply.window, reply.desk, side, document))
    return reply


def get_actual_pair(connection, window, left_id, right_id):
    actuals = []
    for side, actual_id in (('left', left_id), ('right', right_id)):
        row = connection.execute('SELECT document FROM assembly_actuals WHERE id = ?', (actual_id,)).fetchone()
        require(row is not None, 404, 'missing_actual', '未收到指定实裁单')
        actual = DeskReceipt.from_data(json.loads(row['document']))
        require((actual.session, actual.window, actual.desk, actual.side, actual.proof) ==
                (window.session, window.window, window.desks[side], side, window.proof),
                409, 'wrong_actual_scope', '实裁单的课次、拼窗、侧别或冻结稿不符')
        actuals.append(actual)
    return ActualPair(*actuals)
