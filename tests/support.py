import json
import sqlite3
from dataclasses import dataclass
from html.parser import HTMLParser
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import ProxyHandler, Request, build_opener

from cut.http import make_desk_server
from lesson.console import make_classroom_server


SAMPLE_PATH = Path(__file__).resolve().parents[1] / 'samples' / 'weekend.json'


def sample():
    return json.loads(SAMPLE_PATH.read_text(encoding='utf-8'))


@dataclass(frozen=True)
class Response:
    status: int
    body: str

    def expect(self, status=200):
        if self.status != status:
            raise AssertionError(f'预期 HTTP {status}，实际 {self.status}：{self.body}')
        return self

    def json(self):
        return json.loads(self.body)


def request(origin, path, data=None, *, form=False, query=None, browser=False):
    if query is not None:
        path += '?' + urlencode(query)
    body = None
    headers = {'Accept': 'text/html'} if browser else {}
    if data is not None:
        if form:
            headers['Content-Type'] = 'application/x-www-form-urlencoded'
            body = urlencode(data).encode('ascii')
        else:
            headers['Content-Type'] = 'application/json'
            body = json.dumps(data).encode('utf-8')
    opener = build_opener(ProxyHandler({}))
    try:
        reply = opener.open(Request(origin + path, data=body, headers=headers), timeout=5)
    except HTTPError as exc:
        reply = exc
    with reply:
        return Response(reply.code, reply.read().decode('utf-8'))


@dataclass(frozen=True)
class BrowserForm:
    action: str
    fields: dict


class WorkPage(HTMLParser):
    def __init__(self, html):
        super().__init__()
        self.forms = {}
        self.current = None
        self.result = []
        self.in_result = False
        self.feed(html)
        self.close()

    def handle_starttag(self, tag, attrs):
        attributes = dict(attrs)
        if tag == 'form' and attributes.get('method') == 'post':
            self.current = BrowserForm(attributes['action'], {})
        elif tag == 'input' and self.current is not None and attributes.get('type') == 'hidden':
            self.current.fields[attributes['name']] = attributes['value']
        elif tag == 'pre' and attributes.get('id') == 'result':
            self.in_result = True

    def handle_endtag(self, tag):
        if tag == 'form' and self.current is not None:
            values = self.current.fields
            self.forms[values['operation'], values['choice']] = self.current
            self.current = None
        if tag == 'pre':
            self.in_result = False

    def handle_data(self, data):
        if self.in_result:
            self.result.append(data)

    def document(self):
        return json.loads(''.join(self.result))


class RunningServer:
    def __init__(self, server):
        self.server = server
        self.port = server.server_port
        self.origin = f'http://127.0.0.1:{self.port}'
        self.thread = Thread(target=server.serve_forever, kwargs={'poll_interval': 0.02}, daemon=True)
        self.thread.start()

    def stop(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)
        if self.thread.is_alive():
            raise RuntimeError('环回服务线程未结束')


class Lab:
    def __init__(self):
        self.directory = TemporaryDirectory()
        self.root = Path(self.directory.name)
        self.class_db = self.root / 'class.sqlite3'
        self.desks = {}
        self.ports = {}
        self.classroom = None
        self.session = 'weekend'
        self.window = 'w1'

    def start(self):
        for side in ('left', 'right'):
            self.start_desk(side)
        self.start_classroom()
        return self

    def stop(self):
        self.stop_classroom()
        for side in list(self.desks):
            self.stop_desk(side)
        self.directory.cleanup()

    def start_desk(self, side):
        service = RunningServer(make_desk_server(self.root / f'{side}.sqlite3', side, side, self.ports.get(side, 0)))
        self.desks[side] = service
        self.ports[side] = service.port

    def stop_desk(self, side):
        self.desks.pop(side).stop()

    def start_classroom(self):
        mapping = {side: f'http://127.0.0.1:{port}' for side, port in self.ports.items()}
        self.classroom = RunningServer(make_classroom_server(self.class_db, mapping))

    def stop_classroom(self):
        if self.classroom is not None:
            self.classroom.stop()
            self.classroom = None

    def key(self, window=None, session=None):
        return {'session': session or self.session, 'window': window or self.window}

    def api(self, path, data=None, *, query=None, status=200):
        return request(self.classroom.origin, path, data, query=query).expect(status).json()

    def prepare(self, *, windows=None, proof=None, initial=None):
        fixture = sample()
        opening = fixture['open']
        if windows is not None:
            opening['windows'] = windows
        self.api('/open', opening)
        for window in opening['windows']:
            key = self.key(window)
            stored = self.api('/window', query=key)
            if stored['proof'] is not None:
                proof = self.api('/proof', query={'id': stored['proof']})
                break
        if proof is None:
            proof = self.api('/freeze', fixture['proof'])
        for name in opening['windows']:
            key = self.key(name)
            self.api('/bind', {**key, 'proof': proof['id']})
            self.api('/initialize_issue', {**key, 'candidates': initial if initial is not None else fixture['initial']})
        return proof

    def edit(self, plan=None, window=None):
        return self.api('/edit', {**self.key(window), 'candidates': plan if plan is not None else sample()['revision']})

    def issue(self, side, revision=1, window=None):
        return self.api('/issue_page', {**self.key(window), 'desk': side, 'revision': revision})

    def workpage(self, side, window=None):
        body = request(self.desks[side].origin, '/cut_page', query=self.key(window)).expect().body
        return WorkPage(body)

    def submit(self, side, form, status=200):
        response = request(self.desks[side].origin, form.action, form.fields, form=True).expect(status)
        return WorkPage(response.body).document()

    def collect(self, reply, window=None, status=200):
        return self.api('/receipt', {**self.key(window), 'desk': reply['desk'], 'id': reply['id']}, status=status)

    def pair(self, left, right, window=None, status=200):
        return self.api('/assemble', {**self.key(window), 'left': left, 'right': right}, status=status)

    def count(self, table, side=None):
        allowed = {'proofs', 'assemblies', 'assembly_actuals', 'issue_replies', 'local_receipts'}
        if table not in allowed:
            raise ValueError(table)
        path = self.class_db if side is None else self.root / f'{side}.sqlite3'
        connection = sqlite3.connect(path)
        try:
            return connection.execute(f'SELECT count(*) FROM {table}').fetchone()[0]
        finally:
            connection.close()


def scenario(case_id, inputs, expected, actual, downstream_expected, downstream_actual, code_paths, oracle):
    print('POINTWISE_SCENARIO ' + json.dumps({
        'case_id': case_id, 'input': inputs, 'expected': expected, 'actual': actual,
        'downstream_expected': downstream_expected, 'downstream_actual': downstream_actual,
        'code_paths': code_paths, 'oracle': oracle,
    }, ensure_ascii=False, sort_keys=True), flush=True)
