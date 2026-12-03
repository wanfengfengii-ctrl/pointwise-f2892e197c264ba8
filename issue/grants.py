from dataclasses import asdict, dataclass
from uuid import uuid4

from issue.revisions import issue_view
from lesson.desks import desk_side
from paper_core import require


@dataclass(frozen=True)
class Grant:
    id: str
    session: str
    window: str
    desk: str
    side: str
    proof: str
    revision: int
    choice: str

    def data(self):
        return asdict(self)


def read_grant(connection, grant_id):
    record = connection.execute('SELECT * FROM issue_grants WHERE id = ?', (grant_id,)).fetchone()
    require(record is not None, 404, 'unknown_grant', '未找到领页出处')
    return Grant(**dict(record))


def issue_page(book, session, name, desk, revision):
    require(type(revision) is int and 0 < revision < 2**63,
            400, 'invalid_revision', '发行版次须为正整数')
    with book.db.transaction(write=True) as connection:
        window, proof = book.context(connection, session, name)
        side = desk_side(connection, session, desk)
        current = book.read_issue(connection, session, name)
        plan = book.read_issue(connection, session, name, revision)
        require(plan is not None, 404, 'unknown_revision', '未找到发行版次')
        view = issue_view(book, connection, plan, window, proof)
        grants = {
            row['choice']: Grant(**dict(row))
            for row in book.read_commitments(connection, session, name, desk)
            if row['revision'] == revision
        }
        if current.revision != revision:
            require(bool(grants), 409, 'stale_revision', '旧版只能补投已经承诺的裁口')
        elif not window.closed:
            for choice, state in view['choices'][side].items():
                if state != 'available' or choice in grants:
                    continue
                grant = Grant('grant-' + uuid4().hex, session, name, desk, side, proof.id, revision, choice)
                connection.execute('''
                    INSERT INTO issue_grants (id, session, window, desk, side, proof, revision, choice)
                    VALUES (:id, :session, :window, :desk, :side, :proof, :revision, :choice)
                ''', grant.data())
                grants[choice] = grant
        actual = view['actuals'][side]
        if actual is not None:
            original = read_grant(connection, actual['grant_id'])
            if all(grant.id != original.id for grant in grants.values()):
                return view, [*grants.values(), original]
        return view, list(grants.values())
