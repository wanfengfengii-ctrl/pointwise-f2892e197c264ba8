import argparse

from cut.intake import DeskStore
from cut.receipts import read_receipt
from cut.workbench import choose, cut_page, show_outcome
from paper_core import Database, Problem, fields, page, scope, serve, text


def make_desk_server(db_path, desk, side, port=0):
    store = DeskStore(Database(db_path), desk, side)

    def dispatch(method, path, data, browser):
        if (method, path) == ('GET', '/'):
            return 200, page(f'{desk}裁切工作台', '<p>请从教室台的领页结果打开本桌拼窗。</p>')
        if (method, path) == ('POST', '/grants'):
            return 200, store.receive_grant(data)
        if (method, path) == ('GET', '/cut_page'):
            fields(data, ('session', 'window'))
            return 200, cut_page(store, *scope(data))
        if (method, path) == ('POST', '/choose'):
            result = choose(store, data)
            return 200, show_outcome(result) if browser else result.data()
        if (method, path) == ('GET', '/receipt'):
            fields(data, ('id',))
            with store.db.transaction() as connection:
                return 200, read_receipt(connection, text(data['id'], '回报号')).data()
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
