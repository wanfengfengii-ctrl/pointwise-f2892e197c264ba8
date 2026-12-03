from join.archive import read_window_acceptance, seal_assembly
from join.compatibility import verify_fit
from join.intake import get_actual_pair
from lesson.windows import get_window
from paper_core import require


def assemble(connection, proofs, session, name, left_id, right_id):
    window = get_window(connection, session, name)
    previous = read_window_acceptance(connection, session, name)
    if previous is not None:
        require((previous.left['id'], previous.right['id']) == (left_id, right_id),
                409, 'fixed_assembly', '该窗已有固定验收')
        return previous
    require(window.proof is not None, 409, 'unbound_window', '拼窗尚未绑定冻结稿')
    actuals = get_actual_pair(connection, window, left_id, right_id)
    proof = proofs.read_frozen(connection, window.proof)
    pair = verify_fit(proof, actuals)
    return seal_assembly(connection, window, actuals, pair)
