import json
from dataclasses import dataclass
from uuid import uuid4

from paper_core import dump, fields, require
from proof.pairings import PairTable, compile_pairings
from proof.patterns import Pattern, read_pattern


@dataclass(frozen=True)
class FrozenProof:
    id: str
    pattern: Pattern
    table: PairTable

    def data(self):
        return {'id': self.id, **self.pattern.data(), 'pairs': self.table.data()}


class ProofStore:
    def __init__(self, db):
        self.db = db
        db.install('''
            CREATE TABLE IF NOT EXISTS proofs (
                id TEXT PRIMARY KEY, document TEXT NOT NULL
            );
        ''')

    def freeze(self, document):
        fields(document, ('pattern', 'left', 'right', 'pairs'))
        pattern = read_pattern(document)
        proof = FrozenProof('proof-' + uuid4().hex, pattern, compile_pairings(pattern, document['pairs']))
        with self.db.transaction(write=True) as connection:
            connection.execute('INSERT INTO proofs VALUES (?, ?)', (proof.id, dump(proof.data())))
        return proof

    def read_frozen(self, connection, proof_id):
        row = connection.execute('SELECT document FROM proofs WHERE id = ?', (proof_id,)).fetchone()
        require(row is not None, 404, 'unknown_proof', '未找到冻结稿')
        document = json.loads(row['document'])
        document.pop('id')
        pattern = read_pattern(document)
        return FrozenProof(proof_id, pattern, compile_pairings(pattern, document['pairs']))
