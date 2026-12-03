import json
import sqlite3
import sys
from http.client import HTTPException

from tests.support import Lab


def run(lab):
    proof = lab.prepare()
    lab.issue('right')
    old = lab.workpage('right').forms
    pending = lab.edit()['choices']['left']
    if pending != {'A1': 'available', 'A2': 'pending'}:
        raise AssertionError(f'改版待查资格不符：{pending}')
    closed = lab.submit('right', old['close', 'B2'])
    rejected = lab.submit('right', old['cut', 'B2'], status=409)
    if rejected['error'] != 'option_closed' or closed['kind'] != 'closure':
        raise AssertionError('闭止没有阻止旧 B2 首次实裁')
    b1 = lab.submit('right', old['cut', 'B1'])
    known = lab.collect(closed)['issue']['choices']['left']
    if known != {'A1': 'available', 'A2': 'available'}:
        raise AssertionError(f'正式闭止结清后的资格不符：{known}')
    lab.issue('left', 2)
    a2 = lab.submit('left', lab.workpage('left').forms['cut', 'A2'])
    lab.collect(a2)
    lab.collect(b1)
    signed = lab.pair(a2['id'], b1['id'])
    archived = lab.api('/archive', query={'id': signed['id']})
    lesson = lab.api('/close', {'session': lab.session})
    if signed['pair'] != ['A2', 'B1'] or signed['proof'] != proof['id'] or (
        signed['left'], signed['right']
    ) != (a2, b1) or signed != archived or not lesson['closed']:
        raise AssertionError('实裁、验收归档或收课的业务结果不一致')
    return {'改版时': pending, '收到 B2 闭止后': known, '旧表单': rejected,
            '实裁与留样': archived, '已结课': lesson['closed']}


def main():
    try:
        lab = Lab()
        try:
            result = run(lab.start())
        finally:
            lab.stop()
        print(json.dumps(result, ensure_ascii=False, indent=2))
        from tests.first_demo import run_practice
        practice = run_practice()
        print('POINTWISE_FIRST_CUT_DEMO ' + json.dumps(practice, ensure_ascii=False, sort_keys=True))
    except AssertionError as exc:
        print(f'业务检查失败：{exc}', file=sys.stderr)
        return 1
    except (OSError, HTTPException, sqlite3.Error, RuntimeError) as exc:
        print(f'演示环境或运行失败：{exc}', file=sys.stderr)
        return 2
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
