import json
from dataclasses import asdict, dataclass
from uuid import uuid4

from paper_core import dump, require


ARCHIVE_SCHEMA = '''
    CREATE TABLE IF NOT EXISTS assemblies (
        id TEXT PRIMARY KEY, session TEXT NOT NULL, window TEXT NOT NULL, document TEXT NOT NULL,
        UNIQUE (session, window), FOREIGN KEY (session, window) REFERENCES windows(session, window)
    );
'''


@dataclass(frozen=True)
class AssemblyRecord:
    id: str
    session: str
    window: str
    proof: str
    pair: list
    left: dict
    right: dict

    def data(self):
        return asdict(self)


def seal_assembly(connection, window, actuals, pair):
    record = AssemblyRecord('fit-' + uuid4().hex, window.session, window.window, window.proof,
                            list(pair), actuals.left.data(), actuals.right.data())
    connection.execute('INSERT INTO assemblies VALUES (?, ?, ?, ?)',
                       (record.id, record.session, record.window, dump(record.data())))
    return record


def archive(connection, record_id):
    row = connection.execute('SELECT document FROM assemblies WHERE id = ?', (record_id,)).fetchone()
    require(row is not None, 404, 'unknown_assembly', '未找到该验收留样')
    return AssemblyRecord(**json.loads(row['document']))


def read_window_acceptance(connection, session, window):
    row = connection.execute('SELECT document FROM assemblies WHERE session = ? AND window = ?',
                             (session, window)).fetchone()
    return AssemblyRecord(**json.loads(row['document'])) if row is not None else None
