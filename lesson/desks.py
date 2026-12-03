from dataclasses import dataclass

from paper_core import fields, require, text


DESK_SCHEMA = '''
    CREATE TABLE IF NOT EXISTS lesson_desks (
        session TEXT NOT NULL REFERENCES lessons(id),
        side TEXT NOT NULL CHECK(side IN ('left', 'right')),
        desk TEXT NOT NULL,
        PRIMARY KEY (session, side), UNIQUE (session, desk)
    );
'''


@dataclass(frozen=True)
class Desk:
    session: str
    side: str
    desk: str


def parse_desks(session, desks):
    fields(desks, ('left', 'right'))
    left = text(desks['left'], '左桌')
    right = text(desks['right'], '右桌')
    require(left != right, 400, 'invalid_desk', '左右桌标识须不同')
    return Desk(session, 'left', left), Desk(session, 'right', right)


def register_desks(connection, desks):
    connection.executemany(
        'INSERT INTO lesson_desks VALUES (?, ?, ?)',
        [(desk.session, desk.side, desk.desk) for desk in desks],
    )


def lesson_desks(connection, session):
    rows = connection.execute('SELECT side, desk FROM lesson_desks WHERE session = ?', (session,))
    return {row['side']: row['desk'] for row in rows}


def desk_side(connection, session, desk):
    row = connection.execute(
        'SELECT side FROM lesson_desks WHERE session = ? AND desk = ?', (session, desk),
    ).fetchone()
    require(row is not None, 404, 'wrong_desk', '该桌不属于本课')
    return row['side']
