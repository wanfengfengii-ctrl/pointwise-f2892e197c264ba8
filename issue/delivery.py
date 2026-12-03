from issue.grants import Grant
from paper_core import Problem, fields, loopback_origin, remote_json, require, text, url


def pack_grant_delivery(grant):
    return {'grant': grant.data()}


def read_grant_delivery(document):
    fields(document, ('grant',))
    raw = fields(document['grant'], ('id', 'session', 'window', 'desk', 'side', 'proof', 'revision', 'choice'))
    values = {key: text(value, key) for key, value in raw.items() if key != 'revision'}
    revision = raw['revision']
    require(type(revision) is int and 0 < revision < 2**63 and values['side'] in ('left', 'right'),
            400, 'invalid_grant', '领页侧别或版次错误')
    return Grant(**values, revision=revision)


def deliver_grant(origin, grant):
    target = loopback_origin(origin)
    result = {'grant_id': grant.id, 'choice': grant.choice}
    try:
        acknowledgement = remote_json(target, '/grants', pack_grant_delivery(grant))
    except Problem as exc:
        return {**result, 'status': 'rejected', 'error': exc.code}
    except OSError:
        return {**result, 'status': 'unknown'}
    if acknowledgement != {'grant_id': grant.id}:
        return {**result, 'status': 'unknown'}
    return {**result, 'status': 'delivered',
            'page': target + url('/cut_page', session=grant.session, window=grant.window)}
