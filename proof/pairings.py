from dataclasses import dataclass

from paper_core import require, text


@dataclass(frozen=True)
class PairTable:
    pairs: frozenset[tuple[str, str]]

    def allows(self, left, right):
        return (left, right) in self.pairs

    def partners(self, side, label):
        require(side in ('left', 'right'), 400, 'invalid_side', '配对侧别错误')
        if side == 'left':
            return {right for left, right in self.pairs if left == label}
        return {left for left, right in self.pairs if right == label}

    def data(self):
        return [list(pair) for pair in sorted(self.pairs)]


def compile_pairings(pattern, entries):
    require(isinstance(entries, list) and entries, 400, 'invalid_pair', '至少需要一组试拼配对')
    left, right = pattern.labels('left'), pattern.labels('right')
    pairs = set()
    for entry in entries:
        require(isinstance(entry, list) and len(entry) == 2,
                400, 'invalid_pair', '每组须依次提供左、右裁口')
        a, b = text(entry[0], '左裁口'), text(entry[1], '右裁口')
        require(a in left and b in right, 400, 'invalid_pair', '配对引用了错侧或未录入的裁口')
        pairs.add((a, b))
    return PairTable(frozenset(pairs))
