import argparse
import json
import signal
from contextlib import contextmanager
from dataclasses import dataclass, field
from http.client import HTTPConnection, HTTPException, RemoteDisconnected
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Event, Lock
from urllib.error import URLError
from urllib.parse import urlsplit

from lesson.console import make_classroom_server
from tests.support import Lab, RunningServer, request


@dataclass
class Drop:
    when: str
    method: str
    path: str | None
    hit: Event = field(default_factory=Event)
    upstream_status: int | None = None


class DeskLink:
    def __init__(self, target_port):
        self.target_port = target_port
        self.lock = Lock()
        self.online = True
        self.armed = None
        link = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                link.relay(self)

            def do_POST(self):
                link.relay(self)

            def log_message(self, format, *args):
                pass

        self.service = RunningServer(ThreadingHTTPServer(("127.0.0.1", 0), Handler))
        self.origin = self.service.origin

    def stop(self):
        self.service.stop()

    def connect(self, online):
        with self.lock:
            self.online = online

    def drop_next(self, when, method="POST", path=None):
        if when not in ("before", "after"):
            raise ValueError("when must be before or after")
        with self.lock:
            if self.armed is not None:
                raise RuntimeError("drop already armed")
            self.armed = Drop(when, method, path)
            return self.armed

    def relay(self, incoming):
        incoming.close_connection = True
        with self.lock:
            if not self.online:
                return
            drop = self.armed
            if drop is not None and (drop.method == incoming.command and
                    (drop.path is None or drop.path == urlsplit(incoming.path).path)):
                self.armed = None
            else:
                drop = None
        length = int(incoming.headers.get("Content-Length", "0"))
        body = incoming.rfile.read(length) if length else None
        if drop is not None and drop.when == "before":
            drop.hit.set()
            return
        headers = {name: incoming.headers[name] for name in ("Content-Type", "Accept")
                   if name in incoming.headers}
        upstream = HTTPConnection("127.0.0.1", self.target_port, timeout=5)
        try:
            upstream.request(incoming.command, incoming.path, body=body, headers=headers)
            with upstream.getresponse() as reply:
                status = reply.status
                payload = reply.read()
                forwarded = [(name, reply.getheader(name))
                             for name in ("Content-Type", "Cache-Control", "Location")]
        except (OSError, HTTPException):
            return
        finally:
            upstream.close()
        if drop is not None:
            drop.upstream_status = status
            drop.hit.set()
            return
        incoming.send_response(status)
        for name, value in forwarded:
            if value is not None:
                incoming.send_header(name, value)
        incoming.send_header("Content-Length", str(len(payload)))
        incoming.end_headers()
        try:
            incoming.wfile.write(payload)
        except (BrokenPipeError, ConnectionResetError):
            pass


class LinkedLab(Lab):
    def __init__(self, classroom_port=0):
        super().__init__()
        self.classroom_port = classroom_port
        self.links = {}

    def start(self):
        for side in ("left", "right"):
            self.start_desk(side)
            self.links[side] = DeskLink(self.desks[side].port)
        self.start_classroom()
        return self

    def start_classroom(self):
        origins = {side: link.origin for side, link in self.links.items()}
        self.classroom = RunningServer(make_classroom_server(self.class_db, origins, self.classroom_port))
        self.classroom_port = self.classroom.port

    def stop(self):
        try:
            super().stop()
        finally:
            for link in self.links.values():
                link.stop()


@contextmanager
def linked_lab(classroom_port=0):
    lab = LinkedLab(classroom_port)
    try:
        yield lab.start()
    finally:
        lab.stop()


def dropped_form(link, form, when, status):
    shot = link.drop_next(when, path=form.action)
    try:
        request(link.origin, form.action, form.fields, form=True)
    except (RemoteDisconnected, URLError):
        pass
    else:
        raise AssertionError("浏览器意外收到了被丢弃的回包")
    if not shot.hit.wait(1) or shot.upstream_status != status:
        raise AssertionError("夹具未在预期的请求边界断开")


def baseline(lab):
    proof = lab.prepare()
    lab.issue("right")
    lab.issue("left")
    right_form = lab.workpage("right").forms["cut", "B2"]
    left_form = lab.workpage("left").forms["cut", "A1"]
    lab.stop_classroom()
    dropped_form(lab.links["right"], right_form, "before", None)
    assert lab.count("local_receipts", "right") == 0
    assert ("cut", "B2") in lab.workpage("right").forms
    dropped_form(lab.links["right"], right_form, "after", 200)
    right = lab.workpage("right").document()
    assert right["kind"] == "actual" and right["choice"] == "B2"
    lab.stop_desk("right")
    lab.start_desk("right")
    assert lab.submit("right", right_form) == right
    assert lab.count("local_receipts", "right") == 1
    left = lab.submit("left", left_form)
    lab.start_classroom()
    lab.collect(right)
    lab.collect(left)
    result = lab.pair(left["id"], right["id"])
    assert result["proof"] == proof["id"] and result["pair"] == ["A1", "B2"]
    assert result["left"] == left and result["right"] == right
    assert lab.api("/archive", query={"id": result["id"]}) == result
    print(json.dumps({"before_drop": "未裁", "after_drop": "B2 原单可复领",
                      "ordinary_cuts": [right["choice"], left["choice"]],
                      "ordinary_archive": result["pair"]}, ensure_ascii=False))


def serve_bootstrap(lab):
    """为浏览器办理预置周末样例：开课、冻结校样并绑定 w1/w2，不发普通领页。

    教师在教室主页“开办先裁练习”面板提交预填候选即可走新流程；
    也可用 tests.first_demo 复演完整办件。
    """
    from tests.support import sample
    fixture = sample()
    opening = {**fixture['open'], 'windows': ['w1', 'w2']}
    opened = lab.api('/open', opening)
    proof = lab.api('/freeze', fixture['proof'])
    bindings = {}
    for window in ('w1', 'w2'):
        bindings[window] = lab.api('/bind', {'session': lab.session, 'window': window,
                                             'proof': proof['id']})
    hint = {
        'ready': True,
        'classroom': lab.classroom.origin,
        'session': lab.session,
        'windows': ['w1', 'w2'],
        'proof': proof['id'],
        'first_open_example': {
            'session': lab.session, 'window': 'w1',
            'candidates': {'left': ['A1', 'A2'], 'right': ['B1', 'B2']},
        },
        'entries': opened.get('entries', {}),
    }
    print('FIRST_CUT_SERVE_READY ' + json.dumps(hint, ensure_ascii=False, sort_keys=True),
          flush=True)
    return hint


def main():
    parser = argparse.ArgumentParser(description="纸艺拼窗的环回演练和浏览器入口")
    parser.add_argument("mode", choices=("baseline", "serve"))
    parser.add_argument("--host", choices=("127.0.0.1",), default="127.0.0.1")
    parser.add_argument("--port", type=int, default=0)
    args = parser.parse_args()
    done = Event()
    signal.signal(signal.SIGTERM, lambda *_: done.set())
    with linked_lab(args.port) as lab:
        if args.mode == "baseline":
            baseline(lab)
        else:
            print(lab.classroom.origin, flush=True)
            try:
                serve_bootstrap(lab)
            except Exception as exc:  # 预置失败不应阻止手工办理页面
                print(f"FIRST_CUT_SERVE_BOOTSTRAP_FAILED {exc!r}", flush=True)
            try:
                done.wait()
            except KeyboardInterrupt:
                pass


if __name__ == "__main__":
    main()
