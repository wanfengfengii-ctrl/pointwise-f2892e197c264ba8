import json
from dataclasses import dataclass

from issue.batches import IssuePlan
from paper_core import require


@dataclass(frozen=True)
class Results:
    actual: dict | None
    live: frozenset[str]
    closed: frozenset[str]


def effective_results(book, connection, session, window, desk):
    committed = {row['choice'] for row in book.read_commitments(connection, session, window, desk)}
    replies = book.read_replies(connection, session, window, desk)
    closed = frozenset(row['choice'] for row in replies if row['kind'] == 'closure')
    actual = next((json.loads(row['document']) for row in replies if row['kind'] == 'actual'), None)
    return Results(actual, frozenset(committed - closed), closed)


def classify_choices(book, connection, plan, window, table):
    results = {
        side: effective_results(book, connection, plan.session, plan.window, desk)
        for side, desk in window.desks.items()
    }
    decisions = {}
    for side, other in (('left', 'right'), ('right', 'left')):
        own, opposing = results[side], results[other]
        status = {}
        candidates = plan.candidates[side]
        common = set(plan.candidates[other]) - opposing.closed
        if opposing.actual is None and not opposing.live and own.actual is None:
            for choice in (set(candidates) - own.closed) | own.live:
                common.intersection_update(table.partners(side, choice))
        for choice in candidates:
            partners = table.partners(side, choice)
            if own.actual is not None:
                decision = 'completed' if choice == own.actual['choice'] else 'incompatible'
            elif choice in own.closed:
                decision = 'closed'
            elif opposing.actual is not None:
                decision = 'available' if opposing.actual['choice'] in partners else 'incompatible'
            elif opposing.live:
                decision = 'available' if opposing.live <= partners else 'pending'
            else:
                decision = 'available' if common else 'pending'
            status[choice] = decision
        decisions[side] = status
    return decisions, {side: facts.actual for side, facts in results.items()}


def issue_view(book, connection, plan, window, proof):
    choices, actuals = classify_choices(book, connection, plan, window, proof.table)
    return {**plan.data(), 'choices': choices, 'actuals': actuals}


def edit(book, connection, session, name, proposed):
    window, proof = book.context(connection, session, name)
    previous = book.read_issue(connection, session, name)
    require(previous is not None, 409, 'no_issue', '拼窗尚未建立首版')
    require(not window.closed, 409, 'lesson_closed', '本课已结课')
    candidates = book.validate_candidates(proof, proposed)
    plan = book.save_revision(connection, IssuePlan(session, name, previous.revision + 1, candidates))
    return issue_view(book, connection, plan, window, proof)
