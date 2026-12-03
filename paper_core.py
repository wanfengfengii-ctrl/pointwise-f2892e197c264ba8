import json
import sqlite3
from contextlib import contextmanager
from html import escape
from http.client import HTTPException
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener


class Problem(Exception):
    def __init__(self, status, code, message):
        super().__init__(message)
        self.status = status
        self.code = code

    def data(self):
        return {'error': self.code, 'message': str(self)}


def require(condition, status, code, message):
    if not condition:
        raise Problem(status, code, message)


def text(value, name):
    require(
        isinstance(value, str) and value.strip()
        and not any(ord(c) < 32 or 127 <= ord(c) <= 159 or 0xD800 <= ord(c) <= 0xDFFF for c in value),
        400, 'invalid_input', f'{name} 必须是非空文字',
    )
    return value


def number(value, name):
    require(type(value) is int, 400, 'invalid_input', f'{name} 必须是整数')
    return value


def fields(data, required, optional=()):
    require(
        isinstance(data, dict) and set(required) <= data.keys()
        and data.keys() <= set(required) | set(optional),
        400, 'invalid_input', '缺少必需字段或含有未知字段',
    )
    return data


def scope(data):
    return text(data.get('session'), '课次'), text(data.get('window'), '拼窗')


def dump(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False)


class Database:
    def __init__(self, path):
        self.path = path

    def connect(self):
        connection = sqlite3.connect(self.path, isolation_level=None, timeout=5)
        connection.row_factory = sqlite3.Row
        connection.execute('PRAGMA foreign_keys = ON')
        return connection

    def install(self, schema):
        connection = self.connect()
        try:
            connection.executescript('BEGIN IMMEDIATE;\n' + schema + '\nCOMMIT;')
        finally:
            connection.close()

    @contextmanager
    def transaction(self, write=False):
        connection = self.connect()
        try:
            connection.execute('BEGIN IMMEDIATE' if write else 'BEGIN')
            yield connection
            connection.commit()
        except BaseException:
            connection.rollback()
            raise
        finally:
            connection.close()


def url(path, **query):
    return path + ('?' + urlencode(query) if query else '')


def form_fields(encoded):
    try:
        parsed = parse_qs(encoded, keep_blank_values=True, strict_parsing=True,
                          max_num_fields=32, errors='strict')
    except ValueError as exc:
        raise Problem(400, 'invalid_form', '表单格式错误') from exc
    require(all(len(values) == 1 for values in parsed.values()),
            400, 'invalid_form', '表单字段重复')
    return {name: values[0] for name, values in parsed.items()}


def json_input(encoded):
    try:
        return json.loads(encoded)
    except ValueError as exc:
        raise Problem(400, 'invalid_json', 'JSON 格式错误') from exc


def page(title, content):
    return (
        '<!doctype html><html lang="zh-CN"><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        f'<title>{escape(title)}</title><style>'
        ':root{color-scheme:light;background:#f5f0e7;color:#252d28}'
        'body{max-width:60rem;margin:3rem auto;padding:0 1.2rem;font:1rem/1.6 system-ui,sans-serif}'
        'h1,h2{line-height:1.25}a{color:#235545}'
        'article,details{background:#fffdf7;border:1px solid #d9d4c8;margin:1rem 0;padding:1rem}'
        'label{display:block;margin:.6rem 0}input,textarea,button{font:inherit;max-width:100%}'
        'textarea{display:block;box-sizing:border-box;width:100%;min-height:7rem}'
        'button{background:#235545;color:#fff;border:0;padding:.35rem .85rem;cursor:pointer}'
        'article form{display:inline-block;margin-right:.6rem}pre{white-space:pre-wrap;overflow-wrap:anywhere}'
        'th,td{text-align:left;padding:.2rem .8rem .2rem 0}'
        '</style><main>'
        f'<h1>{escape(title)}</h1>{content}</main></html>'
    )


def data_block(value):
    return f'<pre id="result">{escape(json.dumps(value, ensure_ascii=False, indent=2))}</pre>'


def serve(port, dispatch):
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            self.handle_request('GET')

        def do_POST(self):
            self.handle_request('POST')

        def handle_request(self, method):
            form = self.headers.get_content_type() == 'application/x-www-form-urlencoded'
            target = urlsplit(self.path)
            browser = form or 'text/html' in self.headers.get('Accept', '') or target.path == '/cut_page'
            try:
                if method == 'GET':
                    data = form_fields(target.query)
                else:
                    length = self.headers.get('Content-Length', '')
                    require(length.isascii() and length.isdecimal() and len(length) <= 9,
                            400, 'invalid_body', '缺少有效的请求长度')
                    length = int(length)
                    require(0 < length <= 1_048_576, 413, 'invalid_body', '请求体长度超限')
                    try:
                        raw = self.rfile.read(length).decode('utf-8')
                    except UnicodeError as exc:
                        raise Problem(400, 'invalid_body', '请求体必须使用 UTF-8') from exc
                    require(form or self.headers.get_content_type() == 'application/json',
                            415, 'invalid_body', '请求须为 JSON 或网页表单')
                    data = form_fields(raw) if form else json_input(raw)
                status, result = dispatch(method, target.path, data, browser)
            except Problem as exc:
                status = exc.status
                result = page('操作未完成', data_block(exc.data())) if browser else exc.data()
            html = isinstance(result, str)
            body = (result if html else dump(result)).encode('utf-8')
            self.send_response(status)
            self.send_header('Content-Type', ('text/html' if html else 'application/json') + '; charset=utf-8')
            self.send_header('Content-Length', str(len(body)))
            self.send_header('Cache-Control', 'no-store')
            self.end_headers()
            try:
                self.wfile.write(body)
            except (BrokenPipeError, ConnectionResetError):
                pass

        def log_message(self, format, *args):
            pass

    return ThreadingHTTPServer(('127.0.0.1', port), Handler)


def loopback_origin(origin):
    try:
        parts = urlsplit(text(origin, '桌端地址'))
        valid = (parts.scheme == 'http' and parts.hostname == '127.0.0.1'
                 and parts.port is not None and parts.port > 0
                 and parts.netloc == f'127.0.0.1:{parts.port}'
                 and not (parts.path or parts.query or parts.fragment))
    except ValueError as exc:
        raise Problem(400, 'invalid_origin', '桌端地址无效') from exc
    require(valid, 400, 'invalid_origin', '桌端地址须为带端口的 IPv4 环回 HTTP 地址')
    return origin


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def remote_json(origin, path, payload=None):
    data = None if payload is None else dump(payload).encode('utf-8')
    request = Request(origin + path, data=data, headers={'Content-Type': 'application/json'})
    opener = build_opener(ProxyHandler({}), NoRedirect())
    try:
        with opener.open(request, timeout=3) as response:
            return json.load(response)
    except HTTPError as exc:
        with exc:
            try:
                detail = json.load(exc)
            except (ValueError, OSError, HTTPException) as malformed:
                raise OSError('桌端 HTTP 回包无法核对') from malformed
        if isinstance(detail, dict) and {'error', 'message'} <= detail.keys() and 400 <= exc.code < 500:
            raise Problem(exc.code, detail['error'], detail['message']) from exc
        raise OSError('桌端 HTTP 回包无法核对') from exc
    except (ValueError, HTTPException) as exc:
        raise OSError('桌端 HTTP 回包无法核对') from exc
