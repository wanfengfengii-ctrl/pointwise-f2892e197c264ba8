from lesson.desks import DESK_SCHEMA, lesson_desks, parse_desks, register_desks
from lesson.windows import WINDOW_SCHEMA, list_session_windows, parse_windows, register_windows
from paper_core import dump, require, text


class SessionStore:
    def __init__(self, db):
        self.db = db
        db.install('''
            CREATE TABLE IF NOT EXISTS lessons (
                id TEXT PRIMARY KEY, original TEXT NOT NULL,
                closed INTEGER NOT NULL DEFAULT 0 CHECK (closed IN (0, 1))
            );
        ''' + DESK_SCHEMA + WINDOW_SCHEMA)

    def open_session(self, session, windows, desks):
        session = text(session, '课次号')
        window_names = parse_windows(windows)
        desk_records = parse_desks(session, desks)
        original = dump({'windows': window_names, 'desks': desks})
        with self.db.transaction(write=True) as connection:
            row = connection.execute('SELECT original FROM lessons WHERE id = ?', (session,)).fetchone()
            if row is None:
                connection.execute('INSERT INTO lessons (id, original) VALUES (?, ?)', (session, original))
                register_desks(connection, desk_records)
                register_windows(connection, session, window_names)
            else:
                require(row['original'] == original, 409, 'session_conflict', '该课次已用不同内容开课')
            return self.get_session(connection, session)

    def get_session(self, connection, session):
        row = connection.execute('SELECT closed FROM lessons WHERE id = ?', (session,)).fetchone()
        require(row is not None, 404, 'unknown_session', '未找到课次')
        return {
            'id': session, 'closed': bool(row['closed']), 'desks': lesson_desks(connection, session),
            'windows': [window.data() for window in list_session_windows(connection, session)],
        }
