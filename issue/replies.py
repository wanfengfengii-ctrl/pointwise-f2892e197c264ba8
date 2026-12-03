from cut.receipts import DeskReceipt
from issue.grants import read_grant
from lesson.desks import desk_side
from lesson.windows import get_window
from paper_core import dump, require


def receipt(book, connection, session, name, desk, document):
    reply = DeskReceipt.from_data(document)
    window = get_window(connection, session, name)
    side = desk_side(connection, session, desk)
    require((reply.session, reply.window, reply.desk, reply.side, reply.proof) ==
            (session, name, desk, side, window.proof),
            409, 'wrong_receipt_scope', '正式回报不属于指定的拼窗和桌次')
    grant = read_grant(connection, reply.grant_id)
    source = reply.data()
    for key in ('id', 'kind', 'grant_id'):
        source.pop(key)
    require(grant.data() == {'id': reply.grant_id, **source},
            409, 'receipt_origin', '正式回报与领页出处不符')
    encoded = dump(reply.data())
    previous = connection.execute('SELECT document FROM issue_replies WHERE id = ?', (reply.id,)).fetchone()
    if previous is not None:
        require(previous['document'] == encoded, 409, 'receipt_conflict', '回报号已有异内容')
        return reply
    for row in book.read_replies(connection, session, name, desk):
        conflict = row['choice'] == reply.choice or row['kind'] == reply.kind == 'actual'
        require(not conflict, 409, 'receipt_conflict', '结论与已收正式回报冲突')
    connection.execute('''
        INSERT INTO issue_replies (id, session, window, desk, kind, choice, grant_id, document)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
    ''', (reply.id, session, name, desk, reply.kind, reply.choice, reply.grant_id, encoded))
    return reply
