import argparse

from cut.intake import DeskStore
from cut.receipts import read_receipt
from cut.workbench import choose, cut_page, show_outcome
from firstcut.desk import PracticeDesk
from firstcut.web import practice_page, result_page
from paper_core import (Database, Problem, data_block, fields, page, scope,
                        serve, text)


def make_desk_server(db_path, desk, side, port=0):
    store = DeskStore(Database(db_path), desk, side)
    practice = PracticeDesk(store.db, store.desk, store.side)

    def state_page(title, payload, session, window):
        back = f'<p><a href="/cut_page?session={session}&window={window}">返回练习工作页</a></p>'
        return page(title, back + data_block(payload))

    def practice_post(handler, data, browser, title):
        status, payload = handler(data)
        if browser:
            return status, result_page(
                title, payload, str(data.get('session', '')), str(data.get('window', '')))
        return status, payload

    def dispatch(method, path, data, browser):
        if (method, path) == ('GET', '/'):
            return 200, page(f'{desk}裁切工作台', '<p>请从教室台的领页结果打开本桌拼窗。</p>')
        if (method, path) == ('POST', '/grants'):
            return 200, store.receive_grant(data)
        if (method, path) == ('GET', '/cut_page'):
            fields(data, ('session', 'window'))
            session, window = scope(data)
            if practice.is_case(session, window):
                return 200, practice_page(practice, session, window)
            return 200, cut_page(store, session, window)
        if (method, path) == ('POST', '/choose'):
            result = choose(store, data, practice)
            return 200, show_outcome(result) if browser else result.data()
        if (method, path) == ('GET', '/receipt'):
            fields(data, ('id',))
            with store.db.transaction() as connection:
                return 200, read_receipt(connection, text(data['id'], '回报号')).data()

        # ---------------- 先裁练习（裁桌端） ----------------
        if (method, path) == ('POST', '/first/provision'):
            return 200, practice.provision(data)
        if (method, path) == ('POST', '/first/peer/sync'):
            return 200, practice.peer_sync(data)
        if (method, path) == ('GET', '/first/link'):
            fields(data, ('id',))
            return 200, practice.link_view(data)
        if (method, path) == ('GET', '/first/state'):
            fields(data, ('session', 'window'))
            session, window = scope(data)
            payload = practice.snapshot(session, window)
            return 200, state_page('先裁练习状态', payload, session, window) if browser else payload
        if (method, path) == ('GET', '/first/request'):
            fields(data, ('session', 'window', 'request_id'))
            payload = practice.request_view(data)
            if browser:
                return 200, state_page('先裁请求查询', payload, data['session'], data['window'])
            return 200, payload
        if (method, path) == ('POST', '/first/claim'):
            return practice_post(practice.claim, data, browser, '先裁申请结果')
        if (method, path) == ('POST', '/first/inspect'):
            return practice_post(practice.inspect, data, browser, '首裁核对结果')
        if (method, path) == ('POST', '/first/cut'):
            return practice_post(practice.cut, data, browser, '先裁练习实裁单')
        raise Problem(404, 'unknown_route', '工作台无此入口')

    return serve(port, dispatch)


def main():
    parser = argparse.ArgumentParser(description='启动纸艺裁切工作台')
    parser.add_argument('--db', required=True)
    parser.add_argument('--desk', required=True)
    parser.add_argument('--side', choices=('left', 'right'), required=True)
    parser.add_argument('--port', type=int, required=True)
    args = parser.parse_args()
    with make_desk_server(args.db, args.desk, args.side, args.port) as server:
        print(f'http://127.0.0.1:{server.server_port}', flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == '__main__':
    main()
