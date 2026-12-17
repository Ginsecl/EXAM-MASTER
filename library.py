"""Helpers for the question library list pages (filters, wrong stats, tags).

Integration points (app.py only needs two calls):

* ``filters(scope)``::
      extra_values, extra_clauses, extra_params = extra_filters(scope, g.user['id'])
      values.update(extra_values)
      clauses.extend(extra_clauses)
      params.extend(extra_params)

* ``question_list(scope)``::
      questions = [unpack(row) for row in rows]
      render_template('questions.html', ..., **library_context(scope, g.user['id'], questions))

All extra SQL clauses assume the ``questions`` table is aliased as ``q`` and
never include the ``WHERE`` keyword, matching the existing app.filters style.
"""
from flask import has_request_context, request, url_for

from db import query

HIGH_FREQ_MIN = 2
STATUS_LABELS = {'0': '0/2', '1': '1/2'}
FREQ_LABELS = {'high': '高频'}
DISPLAY_KEYS = ('search', 'type', 'category', 'difficulty', 'status', 'freq', 'tag')
CHIP_LABELS = {
    'search': '搜索', 'type': '题型', 'category': '分类', 'difficulty': '难度',
    'status': '进度', 'freq': '状态', 'tag': '标签',
}
EMPTY_WRONG_STATS = {'streak0': 0, 'streak1': 0, 'high': 0, 'total': 0}


def _request_value(name):
    if not has_request_context():
        return ''
    return (request.values.get(name) or '').strip()


def _extra_values():
    values = {}
    status = _request_value('status')
    if status in STATUS_LABELS:
        values['status'] = status
    freq = _request_value('freq')
    if freq in FREQ_LABELS:
        values['freq'] = freq
    tag = _request_value('tag')
    if tag:
        values['tag'] = tag
    source = _request_value('source')
    if source in ('wrong', 'favorites'):
        values['source'] = source
    return values


def extra_filters(scope, uid, values=None):
    """Return ``(extra non-empty values, SQL clauses without WHERE, params)``.

    Recognised extra filters:
      * ``status=0|1``  - wrong questions with streak 0/2 or 1/2
      * ``freq=high``   - wrong questions missed at least HIGH_FREQ_MIN times
      * ``tag=<text>``  - questions inside the user's favorites with this tag
      * ``source=wrong|favorites`` - carry the origin list into random/sequential
        practice so filtered wrong/favorite sets stay restricted.
    """
    if values is None:
        values = _extra_values()
    clauses, params = [], []
    status = values.get('status')
    if status in STATUS_LABELS:
        clauses.append('q.id IN (SELECT question_id FROM review_status '
                       'WHERE user_id=? AND streak<2 AND streak=?)')
        params.extend([uid, int(status)])
    if values.get('freq') in FREQ_LABELS:
        clauses.append('q.id IN (SELECT question_id FROM review_status '
                       'WHERE user_id=? AND streak<2 AND mistakes>=?)')
        params.extend([uid, HIGH_FREQ_MIN])
    if values.get('tag'):
        clauses.append('EXISTS (SELECT 1 FROM favorites ft '
                       'WHERE ft.question_id=q.id AND ft.user_id=? AND ft.tag=?)')
        params.extend([uid, values['tag']])
    source = values.get('source')
    if source == 'wrong' and scope != 'wrong':
        clauses.append('q.id IN (SELECT question_id FROM review_status '
                       'WHERE user_id=? AND streak<2)')
        params.append(uid)
    elif source == 'favorites' and scope != 'favorites':
        clauses.append('EXISTS (SELECT 1 FROM favorites fs '
                       'WHERE fs.question_id=q.id AND fs.user_id=?)')
        params.append(uid)
    return values, clauses, params


def _base_values():
    """Non-empty search/type/category/difficulty values from the request."""
    if not has_request_context():
        return {}
    values = {}
    search = (request.values.get('search') or '').strip() or (request.values.get('query') or '').strip()
    if search:
        values['search'] = search
    for key in ('type', 'category', 'difficulty'):
        value = (request.values.get(key) or '').strip()
        if value and value != 'all':
            values[key] = value
    return values


def base_clauses(values):
    """Shared by the library, filter counts, practice and saved progress."""
    clauses, params = [], []
    if values.get('search'):
        # Search option values, never the option labels or choice answer keys.
        clauses.append('''(instr(lower(q.stem), lower(?)) OR instr(lower(q.id), lower(?))
                         OR (q.qtype = '填空题' AND instr(lower(q.answer), lower(?)))
                         OR (q.qtype IN ('单选题','多选题') AND EXISTS (
                             SELECT 1 FROM json_each(q.options) AS opt
                             WHERE instr(lower(opt.value), lower(?))
                         )))''')
        params.extend([values['search']] * 4)
    for key, column in (('type', 'qtype'), ('category', 'category'), ('difficulty', 'difficulty')):
        if values.get(key) and values[key] != 'all':
            clauses.append(f'q.{column}=?')
            params.append(values[key])
    return clauses, params


def _active_query():
    """Non-empty current filter values, ready for ``url_for(**query)``."""
    active = _base_values()
    for key, value in _extra_values().items():
        if key != 'source':
            active[key] = value
    return active


def _url(endpoint, params):
    if not has_request_context():
        return '#'
    target = endpoint or request.endpoint
    clean = {key: value for key, value in (params or {}).items() if value not in (None, '')}
    try:
        return url_for(target, **clean)
    except Exception:
        return '#'


def _without(params, *keys):
    return {key: value for key, value in params.items() if key not in keys}


def _wrong_stats(uid, base_clauses=(), base_params=()):
    clauses = ['r.user_id=?', 'r.streak<2', *base_clauses]
    row = query(
        'SELECT '
        'COALESCE(SUM(CASE WHEN r.streak=0 THEN 1 ELSE 0 END),0) AS streak0, '
        'COALESCE(SUM(CASE WHEN r.streak=1 THEN 1 ELSE 0 END),0) AS streak1, '
        'COALESCE(SUM(CASE WHEN r.mistakes>=? THEN 1 ELSE 0 END),0) AS high, '
        'COUNT(*) AS total '
        'FROM review_status r JOIN questions q ON q.id=r.question_id '
        'WHERE ' + ' AND '.join(clauses),
        [HIGH_FREQ_MIN, uid, *base_params], one=True) or {}
    return {key: int(row.get(key) or 0) for key in EMPTY_WRONG_STATS}


def _wrong_meta(uid, questions):
    qids = []
    for item in questions or []:
        qid = item.get('id') if isinstance(item, dict) else getattr(item, 'id', None)
        if qid is not None:
            qids.append(str(qid))
    if not qids:
        return {}
    placeholders = ','.join('?' for _ in qids)
    rows = query(
        'SELECT r.question_id, r.mistakes, r.streak, '
        "COALESCE(datetime(h.timestamp,'localtime'),'') AS last_error_time "
        'FROM review_status r LEFT JOIN history h ON h.id=r.last_error '
        'WHERE r.user_id=? AND r.question_id IN (' + placeholders + ')',
        [uid, *qids])
    meta = {}
    for row in rows:
        full = row.get('last_error_time') or ''
        meta[row['question_id']] = {
            'mistakes': int(row.get('mistakes') or 0),
            'streak': int(row.get('streak') or 0),
            'last_error_time': full[:16],
            'last_error_full': full,
        }
    for item in questions or []:
        if isinstance(item, dict):
            qid = str(item.get('id'))
            info = meta.setdefault(qid, {'mistakes': 0, 'streak': 0,
                                         'last_error_time': '', 'last_error_full': ''})
            item['mistakes'] = info['mistakes']
            item['streak'] = info['streak']
            item['last_error_time'] = info['last_error_time']
    return meta


def _favorite_data(uid, base_clauses=(), base_params=()):
    base = (' AND ' + ' AND '.join(base_clauses)) if base_clauses else ''
    rows = query(
        'SELECT f.tag AS tag, COUNT(*) AS n FROM favorites f '
        'JOIN questions q ON q.id=f.question_id '
        "WHERE f.user_id=? AND f.tag IS NOT NULL AND TRIM(f.tag)!=''" + base +
        ' GROUP BY f.tag ORDER BY f.tag', [uid, *base_params])
    tags = [{'tag': row['tag'], 'count': int(row.get('n') or 0)} for row in rows]
    total_row = query(
        'SELECT COUNT(*) AS n FROM favorites f '
        'JOIN questions q ON q.id=f.question_id WHERE f.user_id=?' + base,
        [uid, *base_params], one=True) or {}
    return tags, int(total_row.get('n') or 0)


def library_context(scope, uid, questions):
    """Extra template kwargs for ``questions.html`` (safe to pass via ``**``)."""
    questions = questions or []
    active = _active_query()
    extra = _extra_values()
    source = extra.get('source')
    endpoint = request.endpoint if has_request_context() else None

    seq_query = dict(active)
    if source:
        seq_query['source'] = source
    if scope in ('wrong', 'favorites'):
        seq_query['source'] = scope
    rand_query = dict(seq_query)

    chips = []
    for key in DISPLAY_KEYS:
        if key not in active:
            continue
        value = active[key]
        display = STATUS_LABELS.get(value) if key == 'status' else FREQ_LABELS.get(value) if key == 'freq' else value
        chips.append({
            'key': key,
            'label': CHIP_LABELS[key],
            'value': display,
            'url': _url(endpoint, _without(active, key)),
        })

    wrong_stats = dict(EMPTY_WRONG_STATS)
    wrong_meta = {}
    wrong_quick = []
    favorite_tags, favorite_total, favorite_quick = [], 0, []

    conditions, base_params = base_clauses(_base_values())

    if scope == 'wrong':
        wrong_stats = _wrong_stats(uid, conditions, base_params)
        wrong_meta = _wrong_meta(uid, questions)
        status = extra.get('status', '')
        freq = extra.get('freq', '')
        base = _without(active, 'status', 'freq')
        wrong_quick = [
            {'label': '全部', 'count': wrong_stats['total'],
             'active': not status and not freq, 'url': _url(endpoint, base)},
            {'label': '0/2', 'count': wrong_stats['streak0'], 'active': status == '0',
             'url': _url(endpoint, _without(active, 'status') if status == '0' else dict(active, status='0'))},
            {'label': '1/2', 'count': wrong_stats['streak1'], 'active': status == '1',
             'url': _url(endpoint, _without(active, 'status') if status == '1' else dict(active, status='1'))},
            {'label': '高频', 'count': wrong_stats['high'], 'active': freq == 'high',
             'url': _url(endpoint, _without(active, 'freq') if freq == 'high' else dict(active, freq='high'))},
        ]
    elif scope == 'favorites':
        favorite_tags, favorite_total = _favorite_data(uid, conditions, base_params)
        tag = extra.get('tag', '')
        base = _without(active, 'tag')
        favorite_quick = [{'label': '全部', 'count': favorite_total,
                           'active': not tag, 'url': _url(endpoint, base)}]
        seen = set()
        for item in favorite_tags:
            seen.add(item['tag'])
            active_tag = tag == item['tag']
            favorite_quick.append({
                'label': item['tag'], 'count': item['count'], 'active': active_tag,
                'url': _url(endpoint, base if active_tag else dict(active, tag=item['tag'])),
            })
        if tag and tag not in seen:
            favorite_quick.append({'label': tag, 'count': 0, 'active': True,
                                   'url': _url(endpoint, base)})

    return {
        'wrong_meta': wrong_meta,
        'wrong_stats': wrong_stats,
        'wrong_quick_filters': wrong_quick,
        'favorite_tags': favorite_tags,
        'favorite_total': favorite_total,
        'favorite_tag_filters': favorite_quick,
        'query': active,
        'seq_query': seq_query,
        'rand_query': rand_query,
        'active_chips': chips,
        'filter_count': len(chips),
        'reset_url': _url(endpoint, {}),
    }
