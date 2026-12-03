from issue.delivery import read_grant_delivery
from issue.grants import Grant
from paper_core import require, text


class DeskStore:
    def __init__(self, db, desk, side):
        self.db = db
        self.desk = text(desk, '桌次')
        require(side in ('left', 'right'), 400, 'invalid_side', '工作台须指定左桌或右桌')
        self.side = side
        db.install('''
            CREATE TABLE IF NOT EXISTS local_station (
                singleton INTEGER PRIMARY KEY CHECK(singleton = 1), desk TEXT NOT NULL, side TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS local_cases (
                session TEXT NOT NULL, window TEXT NOT NULL, proof TEXT NOT NULL,
                PRIMARY KEY (session, window)
            );
            CREATE TABLE IF NOT EXISTS local_grants (
                id TEXT PRIMARY KEY, session TEXT NOT NULL, window TEXT NOT NULL,
                desk TEXT NOT NULL, side TEXT NOT NULL, proof TEXT NOT NULL,
                revision INTEGER NOT NULL, choice TEXT NOT NULL,
                UNIQUE (session, window, revision, choice),
                FOREIGN KEY (session, window) REFERENCES local_cases(session, window)
            );
            CREATE TABLE IF NOT EXISTS local_receipts (
                id TEXT PRIMARY KEY, kind TEXT NOT NULL CHECK(kind IN ('actual', 'closure')),
                session TEXT NOT NULL, window TEXT NOT NULL, desk TEXT NOT NULL,
                side TEXT NOT NULL, proof TEXT NOT NULL, revision INTEGER NOT NULL,
                grant_id TEXT NOT NULL REFERENCES local_grants(id), choice TEXT NOT NULL,
                UNIQUE (session, window, kind, choice)
            );
            CREATE UNIQUE INDEX IF NOT EXISTS desk_one_actual ON local_receipts(session, window)
                WHERE kind = 'actual';
        ''')
        with db.transaction(write=True) as connection:
            connection.execute('INSERT OR IGNORE INTO local_station VALUES (1, ?, ?)', (desk, side))
            row = connection.execute('SELECT desk, side FROM local_station WHERE singleton = 1').fetchone()
            require(tuple(row) == (desk, side), 409, 'station_conflict', '桌库属于另一工作台')

    def receive_grant(self, document):
        grant = read_grant_delivery(document)
        require((grant.desk, grant.side) == (self.desk, self.side), 409, 'wrong_desk', '这份领页属于另一桌')
        require(not self.is_practice_window(grant.session, grant.window), 409,
                'practice_window', '该拼窗是先裁练习窗，不接受普通领页投递')
        with self.db.transaction(write=True) as connection:
            key = (grant.session, grant.window)
            case = connection.execute('SELECT proof FROM local_cases WHERE session = ? AND window = ?', key).fetchone()
            if case is None:
                connection.execute('INSERT INTO local_cases VALUES (?, ?, ?)', (*key, grant.proof))
            else:
                require(case['proof'] == grant.proof, 409, 'proof_conflict', '该办件已有不同冻结稿')
            rows = connection.execute('''
                SELECT * FROM local_grants WHERE id = ? OR
                (session = ? AND window = ? AND revision = ? AND choice = ?)
            ''', (grant.id, *key, grant.revision, grant.choice)).fetchall()
            if rows:
                require(len(rows) == 1 and dict(rows[0]) == grant.data(),
                        409, 'grant_conflict', '领页出处与已收记录冲突')
            else:
                connection.execute('''
                    INSERT INTO local_grants VALUES (:id, :session, :window, :desk, :side, :proof, :revision, :choice)
                ''', grant.data())
        return {'grant_id': grant.id}

    def is_practice_window(self, session, window):
        with self.db.transaction() as connection:
            exists = connection.execute(
                "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'first_cases'").fetchone()
            if exists is None:
                return False
            row = connection.execute(
                'SELECT 1 FROM first_cases WHERE session = ? AND window = ?',
                (session, window)).fetchone()
            return row is not None

    def get_case(self, connection, session, window):
        rows = connection.execute('''
            SELECT * FROM local_grants WHERE session = ? AND window = ? ORDER BY revision, choice
        ''', (session, window)).fetchall()
        require(bool(rows), 404, 'unknown_case', '本桌未领取该拼窗')
        return [Grant(**dict(row)) for row in rows]

    def grant_for_action(self, connection, action):
        row = connection.execute('''
            SELECT * FROM local_grants WHERE id = ? AND session = ? AND window = ? AND choice = ?
        ''', (action.grant_id, action.session, action.window, action.choice)).fetchone()
        require(row is not None, 409, 'invalid_action', '表单与本桌领页出处不符')
        return Grant(**dict(row))
