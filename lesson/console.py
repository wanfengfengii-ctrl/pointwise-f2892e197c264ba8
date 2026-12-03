import argparse
from html import escape

from issue.batches import IssueBook
from issue.delivery import deliver_grant
from issue.grants import issue_page, read_grant
from issue.replies import receipt
from issue.revisions import edit, issue_view
from firstcut.classroom import (FIRST_SCHEMA, assemble_practice,
                                 collect_practice_receipt, open_practice,
                                 practice_view, read_practice_row)
from join.archive import ARCHIVE_SCHEMA, archive
from join.assembly import assemble
from join.intake import ACTUAL_SCHEMA, receive_actual
from lesson.closeout import close_session
from lesson.sessions import SessionStore
from lesson.windows import bind_proof, get_window
from paper_core import (Database, Problem, data_block, fields, json_input, loopback_origin,
                        page, remote_json, require, scope, serve, text, url)
from proof.revisions import ProofStore


class Classroom:
    def __init__(self, db_path, desks):
        self.origins = {text(desk, '桌次'): loopback_origin(origin) for desk, origin in desks.items()}
        self.db = Database(db_path)
        self.proofs = ProofStore(self.db)
        self.sessions = SessionStore(self.db)
        self.issue = IssueBook(self.db, self.proofs)
        self.db.install(ACTUAL_SCHEMA + ARCHIVE_SCHEMA + FIRST_SCHEMA)

    def origin(self, desk):
        origin = self.origins.get(desk)
        require(origin is not None, 409, 'desk_unconfigured', '教室台未配置该桌的回报来源')
        return origin

    def open(self, data):
        fields(data, ('session', 'windows', 'desks'))
        fields(data['desks'], ('left', 'right'))
        for desk in data['desks'].values():
            self.origin(text(desk, '桌次'))
        result = self.sessions.open_session(data['session'], data['windows'], data['desks'])
        return self.session_links(result)

    def session_links(self, result):
        result['entries'] = {
            window['window']: {
                side: self.origin(desk) + url('/cut_page', session=result['id'], window=window['window'])
                for side, desk in result['desks'].items()
            } for window in result['windows']
        }
        return result

    def issue_view(self, connection, session, name, plan=None):
        window, proof = self.issue.context(connection, session, name)
        if plan is None:
            plan = self.issue.read_issue(connection, session, name)
        require(plan is not None, 404, 'no_issue', '拼窗尚未建立首版')
        return issue_view(self.issue, connection, plan, window, proof)

    def publish(self, data):
        fields(data, ('session', 'window', 'desk', 'revision'))
        session, name = scope(data)
        desk = text(data['desk'], '桌次')
        origin = self.origin(desk)
        view, grants = issue_page(self.issue, session, name, desk, data['revision'])
        deliveries = [deliver_grant(origin, grant) for grant in grants]
        return {**view, 'grants': [grant.data() for grant in grants], 'delivery': deliveries}

    def resend(self, data):
        fields(data, ('id',))
        with self.db.transaction() as connection:
            grant = read_grant(connection, text(data['id'], '领页出处'))
        return {'grant': grant.data(), 'delivery': [deliver_grant(self.origin(grant.desk), grant)]}

    def collect(self, data):
        fields(data, ('session', 'window', 'desk', 'id'))
        session, name = scope(data)
        desk = text(data['desk'], '桌次')
        receipt_id = text(data['id'], '回报号')
        try:
            document = remote_json(self.origin(desk), url('/receipt', id=receipt_id))
        except OSError as exc:
            raise Problem(503, 'receipt_unavailable', '桌端回报暂不可查，发行资格保持原状') from exc
        require(isinstance(document, dict) and document.get('id') == receipt_id,
                409, 'receipt_identity', '桌端返回的回报号不符')
        with self.db.transaction() as connection:
            practice = read_practice_row(connection, session, name)
        if practice is not None:
            try:
                link_document = remote_json(self.origin(desk), url('/first/link', id=receipt_id))
            except OSError as exc:
                raise Problem(503, 'receipt_unavailable',
                              '桌端练习承接链暂不可查，练习资格保持原状') from exc
            with self.db.transaction(write=True) as connection:
                return collect_practice_receipt(
                    self, connection, session, name, desk, receipt_id, document, link_document)
        with self.db.transaction(write=True) as connection:
            reply = receipt(self.issue, connection, session, name, desk, document)
            if reply.kind == 'actual':
                receive_actual(connection, reply)
            return {'receipt': reply.data(), 'issue': self.issue_view(connection, session, name)}

    def read(self, path, data):
        with self.db.transaction() as connection:
            if path == '/session':
                fields(data, ('session',))
                return self.session_links(self.sessions.get_session(connection, text(data['session'], '课次')))
            if path == '/window':
                fields(data, ('session', 'window'))
                return get_window(connection, *scope(data)).data()
            if path == '/issue':
                fields(data, ('session', 'window'))
                return self.issue_view(connection, *scope(data))
            if path == '/first/practice':
                fields(data, ('session', 'window'))
                view = practice_view(connection, *scope(data))
                require(view is not None, 404, 'unknown_practice', '该拼窗未开办先裁练习')
                return view
            if path == '/proof':
                fields(data, ('id',))
                return self.proofs.read_frozen(connection, text(data['id'], '冻结稿号')).data()
            if path == '/archive':
                fields(data, ('id',))
                return archive(connection, text(data['id'], '验收号')).data()
        raise Problem(404, 'unknown_route', '教室台无此入口')

    def change(self, path, data):
        if path == '/open':
            return self.open(data)
        if path == '/first/open':
            return open_practice(self, data)
        if path == '/freeze':
            return self.proofs.freeze(data).data()
        if path == '/issue_page':
            fields(data, ('session', 'window', 'desk', 'revision'))
            with self.db.transaction() as connection:
                require(read_practice_row(connection, *scope(data)) is None, 409,
                        'practice_window', '练习窗不得经普通发页绕办')
            return self.publish(data)
        if path == '/deliver':
            return self.resend(data)
        if path == '/receipt':
            return self.collect(data)
        with self.db.transaction(write=True) as connection:
            if path == '/bind':
                fields(data, ('session', 'window', 'proof'))
                return bind_proof(connection, self.proofs, *scope(data), text(data['proof'], '冻结稿号')).data()
            if path in ('/initialize_issue', '/edit'):
                fields(data, ('session', 'window', 'candidates'))
                key = scope(data)
                require(read_practice_row(connection, *key) is None, 409,
                        'practice_window', '练习窗使用先裁练习候选，不能走普通发行')
                if path == '/edit':
                    return edit(self.issue, connection, *key, data['candidates'])
                plan = self.issue.initialize_issue(connection, *key, data['candidates'])
                return self.issue_view(connection, *key, plan)
            if path == '/assemble':
                fields(data, ('session', 'window', 'left', 'right'))
                key = scope(data)
                left_id = text(data['left'], '左实裁号')
                right_id = text(data['right'], '右实裁号')
                if read_practice_row(connection, *key) is not None:
                    return assemble_practice(connection, self.proofs, *key, left_id, right_id).data()
                return assemble(connection, self.proofs, *key, left_id, right_id).data()
            if path == '/close':
                fields(data, ('session',))
                return self.session_links(close_session(self.sessions, connection, text(data['session'], '课次')))
        raise Problem(404, 'unknown_route', '教室台无此入口')


def _panel(title, action, keys, method='post', example=None):
    labels = {'session': '课次', 'window': '拼窗', 'proof': '冻结稿号', 'id': '编号',
              'desk': '桌次', 'revision': '版次', 'left': '左实裁号', 'right': '右实裁号'}
    controls = [f'<label>{labels[key]} <input name="{key}" required></label>' for key in keys]
    if example is not None:
        controls.append('<label>业务数据（JSON）<textarea name="document" required>'
                        + escape(example) + '</textarea></label>')
    return (f'<details><summary>{title}</summary><form action="{action}" method="{method}">'
            + ''.join(controls) + '<button>提交</button></form></details>')


def _home():
    key = ('session', 'window')
    candidates = '{"candidates":{"left":["A1"],"right":["B1","B2"]}}'
    calibrate = [
        _panel('开课分桌', '/open', (), example='{"session":"weekend","windows":["w1"],"desks":{"left":"left","right":"right"}}'),
        _panel('冻结试拼校样', '/freeze', (), example='{"pattern":"纸窗","left":[{"label":"A1","mm":12}],'
               '"right":[{"label":"B1","mm":5}],"pairs":[["A1","B1"]]}'),
        _panel('查冻结稿', '/proof', ('id',), 'get'),
        _panel('绑定拼窗稿', '/bind', (*key, 'proof')),
        _panel('查课次和桌端入口', '/session', ('session',), 'get'),
    ]
    work = [
        _panel('登记首版', '/initialize_issue', key, example=candidates),
        _panel('改版候选', '/edit', key, example=candidates),
        _panel('查发行资格', '/issue', key, 'get'),
        _panel('按桌领页', '/issue_page', (*key, 'desk', 'revision')),
        _panel('按出处补投领页', '/deliver', ('id',)),
        _panel('取桌端正式回报', '/receipt', (*key, 'desk', 'id')),
    ]
    practice = [
        _panel('开办先裁练习（固定候选）', '/first/open', (),
               example='{"session":"weekend","window":"w1",'
                       '"candidates":{"left":["A1","A2"],"right":["B1","B2"]}}'),
        _panel('查先裁练习与承接链', '/first/practice', key, 'get'),
    ]
    finish = [
        _panel('拼窗验收', '/assemble', (*key, 'left', 'right')),
        _panel('查固定留样', '/archive', ('id',), 'get'),
        _panel('收课', '/close', ('session',)),
    ]
    return page('纸艺拼窗课堂', '<h2>开课与校样</h2>' + ''.join(calibrate)
                + '<h2>发行与实裁</h2>' + ''.join(work)
                + '<h2>先裁练习（已绑冻稿且未发普通领页的窗）</h2>' + ''.join(practice)
                + '<h2>验收与收课</h2>' + ''.join(finish))


def _browser_input(data):
    values = dict(data)
    if 'document' in values:
        document = json_input(values.pop('document'))
        require(isinstance(document, dict) and not (document.keys() & values.keys()),
                400, 'invalid_input', '业务数据须为对象，且不能覆盖已有表单项')
        values.update(document)
    if 'revision' in values and isinstance(values['revision'], str):
        raw = values['revision']
        require(raw.isascii() and raw.isdecimal() and len(raw) <= 19,
                400, 'invalid_revision', '请输入正整数版次')
        values['revision'] = int(raw)
    return values


def _browser_result(result):
    content = '<p><a href="/">返回教室台</a></p>'
    view = result.get('issue', result)
    if 'choices' in view:
        states = {'available': '可领', 'pending': '待查', 'incompatible': '不相容',
                  'closed': '已闭止', 'completed': '已实裁'}
        content += '<table><thead><tr><th>桌侧</th><th>裁口</th><th>资格</th></tr></thead><tbody>'
        for side, choices in view['choices'].items():
            for choice, state in choices.items():
                caption = '左桌' if side == 'left' else '右桌'
                content += f'<tr><td>{caption}</td><td>{escape(choice)}</td><td>{states[state]}</td></tr>'
        content += '</tbody></table>'
    links = {item['page'] for item in result.get('delivery', []) if 'page' in item}
    for entries in result.get('entries', {}).values():
        if isinstance(entries, dict):
            links.update(entries.values())
        elif isinstance(entries, str):
            links.add(entries)
    for link in sorted(links):
        content += f'<p><a href="{escape(link)}">{escape(link)}</a></p>'
    return page('教室台办理结果', content + data_block(result))


def make_classroom_server(db_path, desks, port=0):
    classroom = Classroom(db_path, desks)

    def dispatch(method, path, data, browser):
        if (method, path) == ('GET', '/'):
            return 200, _home()
        if method == 'GET':
            result = classroom.read(path, data)
        else:
            require(isinstance(data, dict), 400, 'invalid_input', '请求须为对象')
            result = classroom.change(path, _browser_input(data) if browser else data)
        return 200, _browser_result(result) if browser else result

    return serve(port, dispatch)


def main():
    parser = argparse.ArgumentParser(description='启动纸艺拼窗教室台')
    parser.add_argument('--db', required=True)
    parser.add_argument('--port', type=int, required=True)
    parser.add_argument('--desk', metavar='ID=URL', action='append', required=True)
    args = parser.parse_args()
    desks = {}
    for item in args.desk:
        desk, separator, origin = item.partition('=')
        if not separator or desk in desks:
            parser.error('--desk 须提供不重复的 ID=URL')
        desks[desk] = origin
    with make_classroom_server(args.db, desks, args.port) as server:
        print(f'http://127.0.0.1:{server.server_port}', flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == '__main__':
    main()
