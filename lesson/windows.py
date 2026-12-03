from dataclasses import asdict, dataclass

from lesson.desks import lesson_desks
from paper_core import require, text


WINDOW_SCHEMA = '''
    CREATE TABLE IF NOT EXISTS windows (
        session TEXT NOT NULL REFERENCES lessons(id), window TEXT NOT NULL,
        proof TEXT REFERENCES proofs(id), PRIMARY KEY (session, window)
    );
'''


@dataclass(frozen=True)
class Window:
    session: str
    window: str
    proof: str | None
    desks: dict
    closed: bool

    def data(self):
        return asdict(self)


def parse_windows(values):
    require(isinstance(values, list) and values, 400, 'invalid_window', '至少登记一个拼窗')
    names = [text(value, '拼窗标识') for value in values]
    require(len(set(names)) == len(names), 400, 'invalid_window', '课内拼窗标识重复')
    return sorted(names)


def register_windows(connection, session, names):
    connection.executemany('INSERT INTO windows (session, window) VALUES (?, ?)',
                           [(session, name) for name in names])


def get_window(connection, session, name):
    row = connection.execute('''
        SELECT windows.proof, lessons.closed FROM windows JOIN lessons ON lessons.id = windows.session
        WHERE windows.session = ? AND windows.window = ?
    ''', (session, name)).fetchone()
    require(row is not None, 404, 'unknown_window', '未找到本课拼窗')
    return Window(session, name, row['proof'], lesson_desks(connection, session), bool(row['closed']))


def list_session_windows(connection, session):
    rows = connection.execute('SELECT window FROM windows WHERE session = ? ORDER BY window', (session,))
    return [get_window(connection, session, row['window']) for row in rows]


def bind_proof(connection, proofs, session, name, proof_id):
    window = get_window(connection, session, name)
    if window.proof == proof_id:
        return window
    require(not window.closed and window.proof is None,
            409, 'fixed_binding', '该拼窗的冻结稿绑定已固定')
    proofs.read_frozen(connection, proof_id)
    connection.execute('UPDATE windows SET proof = ? WHERE session = ? AND window = ?',
                       (proof_id, session, name))
    return get_window(connection, session, name)
