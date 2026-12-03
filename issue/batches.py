import json
from dataclasses import dataclass

from lesson.windows import get_window
from paper_core import dump, fields, require, text


@dataclass(frozen=True)
class IssuePlan:
    session: str
    window: str
    revision: int
    candidates: dict

    def data(self):
        return {'session': self.session, 'window': self.window,
                'revision': self.revision, 'candidates': self.candidates}


class IssueBook:
    def __init__(self, db, proofs):
        self.db = db
        self.proofs = proofs
        db.install('''
            CREATE TABLE IF NOT EXISTS issue_plans (
                session TEXT NOT NULL, window TEXT NOT NULL, revision INTEGER NOT NULL,
                candidates TEXT NOT NULL, PRIMARY KEY (session, window, revision),
                FOREIGN KEY (session, window) REFERENCES windows(session, window)
            );
            CREATE TABLE IF NOT EXISTS issue_grants (
                id TEXT PRIMARY KEY, session TEXT NOT NULL, window TEXT NOT NULL,
                desk TEXT NOT NULL, side TEXT NOT NULL, proof TEXT NOT NULL,
                revision INTEGER NOT NULL, choice TEXT NOT NULL,
                UNIQUE (session, window, desk, revision, choice),
                FOREIGN KEY (session, window, revision) REFERENCES issue_plans(session, window, revision)
            );
            CREATE TABLE IF NOT EXISTS issue_replies (
                id TEXT PRIMARY KEY, session TEXT NOT NULL, window TEXT NOT NULL,
                desk TEXT NOT NULL, kind TEXT NOT NULL CHECK(kind IN ('actual', 'closure')),
                choice TEXT NOT NULL, grant_id TEXT NOT NULL REFERENCES issue_grants(id),
                document TEXT NOT NULL, UNIQUE (session, window, desk, kind, choice)
            );
            CREATE UNIQUE INDEX IF NOT EXISTS issue_one_actual ON issue_replies(session, window, desk)
                WHERE kind = 'actual';
        ''')

    def context(self, connection, session, name):
        window = get_window(connection, session, name)
        require(window.proof is not None, 409, 'unbound_window', '拼窗尚未绑定冻结稿')
        return window, self.proofs.read_frozen(connection, window.proof)

    def validate_candidates(self, proof, proposed):
        fields(proposed, ('left', 'right'))
        candidates = {}
        for side, choices in proposed.items():
            require(isinstance(choices, list), 400, 'invalid_choices', '分桌候选须为数组')
            labels = {text(choice, '候选裁口') for choice in choices}
            require(labels <= proof.pattern.labels(side), 400, 'unknown_choice', '候选引用未知或错侧裁口')
            candidates[side] = sorted(labels)
        return candidates

    def initialize_issue(self, connection, session, name, proposed):
        window, proof = self.context(connection, session, name)
        candidates = self.validate_candidates(proof, proposed)
        previous = self.read_issue(connection, session, name)
        if previous is not None:
            first = self.read_issue(connection, session, name, 1)
            require(first.candidates == candidates, 409, 'issue_exists', '已有首版候选，请使用改版入口')
            return previous
        require(not window.closed, 409, 'lesson_closed', '本课已结课')
        return self.save_revision(connection, IssuePlan(session, name, 1, candidates))

    def read_issue(self, connection, session, name, revision=None):
        params = (session, name)
        query = 'SELECT revision, candidates FROM issue_plans WHERE session = ? AND window = ?'
        if revision is not None:
            query += ' AND revision = ?'
            params += (revision,)
        row = connection.execute(query + ' ORDER BY revision DESC LIMIT 1', params).fetchone()
        if row is None:
            return None
        return IssuePlan(session, name, row['revision'], json.loads(row['candidates']))

    def read_commitments(self, connection, session, name, desk):
        return connection.execute('''
            SELECT * FROM issue_grants WHERE session = ? AND window = ? AND desk = ?
            ORDER BY revision, choice
        ''', (session, name, desk)).fetchall()

    def read_replies(self, connection, session, name, desk):
        return connection.execute('''
            SELECT * FROM issue_replies WHERE session = ? AND window = ? AND desk = ?
        ''', (session, name, desk)).fetchall()

    def save_revision(self, connection, plan):
        connection.execute('INSERT INTO issue_plans VALUES (?, ?, ?, ?)',
                           (plan.session, plan.window, plan.revision, dump(plan.candidates)))
        return plan
