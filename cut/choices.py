from cut.receipts import case_outcome, record_actual, record_closure
from paper_core import require


def commit_cut(store, action):
    with store.db.transaction(write=True) as connection:
        grant = store.grant_for_action(connection, action)
        actual, closed = case_outcome(connection, grant.session, grant.window)
        if actual is not None:
            require(actual.grant_id == grant.id, 409, 'already_cut', '该桌已用另一操作实裁')
            return actual
        require(grant.choice not in closed, 409, 'option_closed', '该裁口已闭止，旧表单不可实裁')
        return record_actual(connection, grant)


def close_option(store, action):
    with store.db.transaction(write=True) as connection:
        grant = store.grant_for_action(connection, action)
        actual, closed = case_outcome(connection, grant.session, grant.window)
        if actual is not None:
            return actual
        if grant.choice in closed:
            return closed[grant.choice]
        return record_closure(connection, grant)
