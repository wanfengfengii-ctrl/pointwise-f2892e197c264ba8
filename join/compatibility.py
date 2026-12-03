from paper_core import require


def verify_fit(proof, pair):
    actual = (pair.left.choice, pair.right.choice)
    require(proof.table.allows(*actual), 409, 'incompatible_pair', '两张实际出片在该冻结稿上不相容')
    return actual
