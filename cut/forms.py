from dataclasses import dataclass
from html import escape

from paper_core import fields, form_fields, require, text


@dataclass(frozen=True)
class FormAction:
    operation: str
    session: str
    window: str
    grant_id: str
    choice: str


def render_cut_form(grant, operation):
    values = {'operation': operation, 'session': grant.session, 'window': grant.window,
              'grant_id': grant.id, 'choice': grant.choice}
    inputs = ''.join(
        f'<input type="hidden" name="{name}" value="{escape(value, quote=True)}">'
        for name, value in values.items()
    )
    label = '确认实裁' if operation == 'cut' else '闭止该裁口'
    return f'<form method="post" action="/choose">{inputs}<button>{label}</button></form>'


def parse_cut_form(data):
    if isinstance(data, str):
        data = form_fields(data)
    fields(data, ('operation', 'session', 'window', 'grant_id', 'choice'))
    values = {name: text(value, name) for name, value in data.items()}
    require(values['operation'] in ('cut', 'close'), 400, 'invalid_operation', '请选择实裁或闭止')
    return FormAction(**values)
