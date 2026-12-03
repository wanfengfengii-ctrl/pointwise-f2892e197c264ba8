"""先裁练习在裁桌工作页上的 HTML 办理界面与结果页。"""
from html import escape

from paper_core import data_block, page, url


def _hidden(name, value):
    return f'<input type="hidden" name="{name}" value="{escape(value, quote=True)}">'


def _text(name, value, label):
    return (f'<label>{escape(label)} '
            f'<input name="{name}" value="{escape(value, quote=True)}" required></label>')


def _form(action, fields, button, extra_inputs=''):
    inputs = ''.join(_hidden(name, value) for name, value in fields)
    return (f'<form method="post" action="{escape(action)}">{inputs}{extra_inputs}'
            f'<button>{escape(button)}</button></form>')


def _receipt_link(receipt_id):
    return f'<a href="{escape(url("/receipt", id=receipt_id))}">{escape(receipt_id)}</a>'


def practice_page(practice, session, window):
    state = practice.snapshot(session, window)
    heading = f'{state["desk"]} · {window} · 先裁练习'
    key_fields = [('session', session), ('window', window)]
    parts = [
        f'<p>课次 {escape(session)} · 冻结稿 {escape(state["proof"])} · '
        f'本桌侧别 {escape(state["side"])} · 对桌 {escape(state["peer"]["desk"])}'
        f'（{escape(state["peer"]["side"])}）</p>',
        f'<p><a href="{escape(url("/first/state", session=session, window=window))}">'
        'JSON 查询本桌先裁状态</a> · '
        f'<a href="{escape(url("/cut_page", session=session, window=window))}">刷新工作页</a></p>',
    ]
    cand_rows = []
    for side in ('left', 'right'):
        caption = '左桌候选' if side == 'left' else '右桌候选'
        labels = '、'.join(escape(label) for label in state['candidates'][side])
        received = {item['choice'] for item in state['received']}
        marked = '、'.join(
            f'{escape(label)}' + ('（已领出处）' if label in received else '')
            for label in state['candidates'][side])
        cand_rows.append(f'<tr><td>{caption}</td><td>{marked}</td></tr>')
    parts.append('<article><h2>固定左右候选（每项均有相容搭档）</h2>'
                 f'<table>{"".join(cand_rows)}</table></article>')

    actual = state.get('actual')
    if actual is not None:
        link = state.get('practice') or {}
        role = '先裁' if link.get('role') == 'first' else '接裁'
        extra = ''
        if link.get('permission_id'):
            extra += f'<p>许可号 <code>{escape(link["permission_id"])}</code> · 角色 {role}</p>'
        if link.get('first_receipt_id'):
            extra += ('<p>接裁所据首裁单 '
                      + _receipt_link(link['first_receipt_id']) + '</p>')
        parts.append(
            f'<article><h2>本桌已正式实裁：{escape(actual["choice"])}</h2>'
            f'<p>原单 {_receipt_link(actual["id"])} · {escape(actual["kind"])}</p>{extra}'
            f'<p><a href="{escape(url("/cut_page", session=session, window=window))}">返回本桌拼窗</a></p>'
            + data_block(state))
        return page(heading, ''.join(parts))

    elig = state['first_eligibility']
    perm = state.get('permission')
    banner = f'<p>先裁资格：{escape(elig["reason"])}</p>'
    if perm:
        banner += (f'<p>全窗唯一许可 <code>{escape(perm["permission_id"])}</code> '
                   f'先裁侧别 {escape(perm["first_side"])}</p>')
    parts.append(f'<article><h2>先裁申请</h2>{banner}')
    claim_form = _form('/first/claim',
                       key_fields + [('operation', 'first_claim'), ('choice', '')],
                       '凭请求号申请先裁',
                       _text('request_id', f'claim-{state["side"]}-1', '请求号'))
    parts.append(claim_form + '</article>')

    parts.append('<article><h2>核对对桌首裁单</h2>'
                 '<p>填入对桌正式首裁实裁单号（actual-…），核对同窗、同冻结稿与练习许可链；'
                 '对桌不可达时结果显示待核，恢复后重投即可。</p>'
                 + _form('/first/inspect',
                         key_fields + [('operation', 'first_inspect'), ('choice', '')],
                         '核对首裁单',
                         _text('first_receipt', '', '对桌首裁单号'))
                 + '</article>')

    if elig['can_cut_first']:
        forms = []
        for choice in state['candidates'][state['side']]:
            forms.append(_form('/first/cut',
                               key_fields + [('operation', 'first_cut'), ('choice', choice)],
                               f'确认先裁 {choice}',
                               _text('request_id', f'first-cut-{choice}', '实裁请求号')))
        parts.append('<article><h2>凭许可先裁（断开对桌也可实裁一次）</h2>'
                     + ''.join(forms) + '</article>')

    follow = state.get('follow_candidates') or []
    if state.get('inspections'):
        latest = state['inspections'][-1]
        forms = []
        for choice in follow:
            forms.append(_form('/first/cut',
                               key_fields + [('operation', 'first_cut'), ('choice', choice),
                                             ('first_receipt', latest['first_receipt'])],
                               f'接裁 {choice}',
                               _text('request_id', f'follow-cut-{choice}', '实裁请求号')))
        reason = state.get('follow_block_reason', '')
        parts.append('<article><h2>接裁（核到首裁单后）</h2>'
                     f'<p>{escape(reason)}</p>'
                     + (''.join(forms) if forms else '<p>当前没有可接裁候选；直接提交不相容裁口将返回 409。</p>')
                     + '</article>')
    else:
        parts.append('<article><h2>接裁</h2>'
                     f'<p>{escape(state.get("follow_block_reason", ""))}</p></article>')

    parts.append('<details><summary>JSON 状态（可查待核、可接裁与挡办原因）</summary>'
                 + data_block(state) + '</details>')
    return page(heading, ''.join(parts))


def result_page(title, payload, session='', window=''):
    back = url('/cut_page', session=session, window=window) if session and window else '/'
    content = (f'<p><a href="{escape(back)}">返回本桌练习工作页</a></p>'
               '<p>同内容可经 JSON 入口办理与查询；业务失败时本页同样展示错误码与原因。</p>'
               + data_block(payload))
    return page(title, content)
