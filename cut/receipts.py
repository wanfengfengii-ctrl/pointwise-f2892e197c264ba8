from dataclasses import asdict, dataclass
from uuid import uuid4

from paper_core import fields, require, text


@dataclass(frozen=True)
class DeskReceipt:
    id: str
    kind: str
    session: str
    window: str
    desk: str
    side: str
    proof: str
    revision: int
    grant_id: str
    choice: str

    def data(self):
        return asdict(self)

    @classmethod
    def from_data(cls, data):
        fields(data, ('id', 'kind', 'session', 'window', 'desk', 'side', 'proof', 'revision', 'grant_id', 'choice'))
        values = {key: text(value, key) for key, value in data.items() if key != 'revision'}
        revision = data['revision']
        require(values['kind'] in ('actual', 'closure') and values['side'] in ('left', 'right')
                and type(revision) is int and 0 < revision < 2**63,
                400, 'invalid_receipt', '正式回报的结论、侧别或版次无效')
        return cls(**values, revision=revision)


def _record(connection, grant, kind):
    source = grant.data()
    source['grant_id'] = source.pop('id')
    reply = DeskReceipt(kind + '-' + uuid4().hex, kind, **source)
    connection.execute('''
        INSERT INTO local_receipts (id, kind, session, window, desk, side, proof, revision, grant_id, choice)
        VALUES (:id, :kind, :session, :window, :desk, :side, :proof, :revision, :grant_id, :choice)
    ''', reply.data())
    return reply


def record_actual(connection, grant):
    return _record(connection, grant, 'actual')


def record_closure(connection, grant):
    return _record(connection, grant, 'closure')


def read_receipt(connection, receipt_id):
    row = connection.execute('SELECT * FROM local_receipts WHERE id = ?', (receipt_id,)).fetchone()
    require(row is not None, 404, 'unknown_receipt', '本桌未找到正式回报')
    return DeskReceipt(**dict(row))


def case_outcome(connection, session, window):
    rows = connection.execute('SELECT * FROM local_receipts WHERE session = ? AND window = ?', (session, window))
    actual = None
    closed = {}
    for row in rows:
        result = DeskReceipt(**dict(row))
        if result.kind == 'actual':
            actual = result
        else:
            closed[result.choice] = result
    return actual, closed
