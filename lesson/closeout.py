from join.archive import read_window_acceptance
from lesson.windows import list_session_windows
from paper_core import Problem


def close_session(sessions, connection, session):
    lesson = sessions.get_session(connection, session)
    if lesson['closed']:
        return lesson
    windows = list_session_windows(connection, session)
    missing = [window.window for window in windows
               if read_window_acceptance(connection, session, window.window) is None]
    if missing:
        raise Problem(409, 'lesson_incomplete', '仍待验收的拼窗：' + '、'.join(missing))
    connection.execute('UPDATE lessons SET closed = 1 WHERE id = ?', (session,))
    return sessions.get_session(connection, session)
