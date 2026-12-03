from html import escape

from cut.choices import close_option, commit_cut
from cut.forms import parse_cut_form, render_cut_form
from cut.receipts import case_outcome
from paper_core import data_block, page, url


def _receipt_link(result):
    target = escape(url('/receipt', id=result.id))
    return f'<a href="{target}">{escape(result.id)}</a>'


def cut_page(store, session, window):
    with store.db.transaction() as connection:
        grants = store.get_case(connection, session, window)
        actual, closed = case_outcome(connection, session, window)
    heading = f'{store.desk} · {window}'
    summary = f'<p>课次 {escape(session)} · 冻结稿 {escape(grants[0].proof)}</p>'
    if actual is not None:
        content = f'<article>已实裁 {escape(actual.choice)} · {_receipt_link(actual)}</article>'
        return page(heading, summary + content + data_block(actual.data()))
    newest = {grant.choice: grant for grant in grants}
    choices = []
    for choice, grant in sorted(newest.items()):
        if choice in closed:
            control = f'已闭止 · {_receipt_link(closed[choice])}'
        else:
            control = render_cut_form(grant, 'cut') + render_cut_form(grant, 'close')
        choices.append(f'<article><h2>{escape(choice)}</h2>{control}</article>')
    return page(heading, summary + ''.join(choices))


def choose(store, submitted):
    action = parse_cut_form(submitted)
    operation = commit_cut if action.operation == 'cut' else close_option
    return operation(store, action)


def show_outcome(result):
    title = '实裁单' if result.kind == 'actual' else '裁口已闭止'
    target = escape(url('/cut_page', session=result.session, window=result.window))
    return page(title, f'<p>{escape(result.choice)} · {_receipt_link(result)}</p>'
                f'<p><a href="{target}">返回本桌拼窗</a></p>' + data_block(result.data()))
