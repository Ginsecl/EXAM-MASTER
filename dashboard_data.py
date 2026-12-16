"""Data helpers for the home overview and the learning statistics page.

Integration point (app.py)::

    from dashboard_data import dashboard_context

    return render_template('dashboard.html', ..., **dashboard_context(uid))

``dashboard_context(uid)`` returns only the *extra* template kwargs, so it can
be merged with the kwargs ``app.index`` already passes (``stats``, ``groups``,
``recent``, ``worst``, ``resume_filters``) without a duplicate keyword error.
``templates/dashboard.html`` reads everything it needs from these extra keys,
so it also renders correctly if the legacy kwargs are dropped later:

* home overview: ``summary``, ``today_stats``, ``week``, ``week_total``,
  ``resume``, ``categories``, ``in_progress``
* statistics: ``trend`` (seven day chart geometry), ``categories``,
  ``difficulty_stats``, ``high_freq_wrong``, ``exam_stats``

Every value is plain data (dicts/lists/numbers/strings) and is safe when the
user has no history, no exams and no saved progress.
"""
import json
from datetime import datetime, timedelta

from db import query, unpack
from library import extra_filters

WEEKDAY_LABELS = ('周一', '周二', '周三', '周四', '周五', '周六', '周日')
SCOPE_LABELS = (('category', '分类'), ('difficulty', '难度'), ('type', '题型'), ('search', '关键词'))
UNCATEGORIZED = '未分类'

# Seven day trend chart geometry (SVG user units). The plot area is 7 slots of
# 100 units starting after a 40 unit gutter reserved for the percentage labels.
CHART_WIDTH = 740
CHART_HEIGHT = 170
CHART_LEFT = 40
CHART_SLOT = 100
PLOT_TOP = 18
PLOT_BOTTOM = 158
PLOT_HEIGHT = PLOT_BOTTOM - PLOT_TOP
BAR_WIDTH = 36


def _stats(uid):
    stats = query('SELECT COUNT(*) AS attempts, COALESCE(SUM(correct),0) AS correct FROM history WHERE user_id=?',
                  (uid,), one=True) or {}
    stats.setdefault('attempts', 0)
    stats.setdefault('correct', 0)
    stats['total'] = query('SELECT COUNT(*) AS n FROM questions', one=True)['n']
    stats['answered'] = query('SELECT COUNT(DISTINCT h.question_id) AS n FROM history h '
                              'JOIN questions q ON q.id=h.question_id WHERE h.user_id=?', (uid,), one=True)['n']
    stats['accuracy'] = round(100 * stats['correct'] / stats['attempts']) if stats['attempts'] else 0
    stats['progress'] = round(100 * stats['answered'] / stats['total']) if stats['total'] else 0
    stats['wrong'] = query('SELECT COUNT(*) AS n FROM review_status h JOIN questions q '
                           'ON q.id=h.question_id WHERE h.user_id=? AND h.streak<2', (uid,), one=True)['n']
    return stats


def _difficulty_stats(uid):
    return query(
        f'SELECT COALESCE(NULLIF(q.difficulty,""),"{UNCATEGORIZED}") AS name, COUNT(*) AS n, '
        'ROUND(AVG(h.correct)*100) AS accuracy FROM history h '
        'JOIN questions q ON h.question_id=q.id WHERE h.user_id=? GROUP BY 1', (uid,))


def _week(uid, today):
    """Return the seven days ending today (oldest first) with per-day counts."""
    start = today - timedelta(days=6)
    rows = query("SELECT date(timestamp,'localtime') AS day, COUNT(*) AS n, COALESCE(SUM(correct),0) AS correct "
                 'FROM history WHERE user_id=? AND date(timestamp,\'localtime\') BETWEEN ? AND ? GROUP BY day',
                 (uid, start.isoformat(), today.isoformat()))
    by_day = {row['day']: row for row in rows}
    week = []
    for offset in range(7):
        day = start + timedelta(days=offset)
        row = by_day.get(day.isoformat()) or {}
        count = int(row.get('n') or 0)
        correct = int(row.get('correct') or 0)
        week.append({
            'date': day.isoformat(),
            'weekday': WEEKDAY_LABELS[day.weekday()],
            'md': f'{day.month}/{day.day}',
            'count': count,
            'correct': correct,
            'accuracy': round(100 * correct / count) if count else None,
            'is_today': day == today,
            'bar_pct': 0,
        })
    return week


def _week_total(week):
    count = sum(day['count'] for day in week)
    correct = sum(day['correct'] for day in week)
    return {'count': count, 'correct': correct, 'accuracy': round(100 * correct / count) if count else 0}


def _trend(week):
    """Build SVG coordinates for the seven day count bars and accuracy line."""
    peak = max((day['count'] for day in week), default=0)
    bars, dots, points, grid = [], [], [], []
    for index, day in enumerate(week):
        cx = CHART_LEFT + index * CHART_SLOT + CHART_SLOT / 2
        count = day['count']
        height = max(6, round(PLOT_HEIGHT * count / peak)) if count and peak else 0
        bars.append({'x': cx - BAR_WIDTH / 2, 'y': PLOT_BOTTOM - height, 'w': BAR_WIDTH, 'h': height,
                     'count': count, 'is_today': day['is_today'], 'md': day['md'], 'weekday': day['weekday']})
        day['bar_pct'] = round(100 * height / PLOT_HEIGHT) if height else 0
        if day['accuracy'] is not None:
            y = round(PLOT_BOTTOM - PLOT_HEIGHT * day['accuracy'] / 100, 1)
            dots.append({'cx': cx, 'y': y, 'accuracy': day['accuracy'], 'md': day['md']})
            points.append(f'{cx},{y}')
    for value in (100, 50, 0):
        grid.append({'y': round(PLOT_BOTTOM - PLOT_HEIGHT * value / 100, 1), 'label': f'{value}%'})
    return {'width': CHART_WIDTH, 'height': CHART_HEIGHT, 'bars': bars, 'dots': dots,
            'points': ' '.join(points), 'grid': grid, 'peak': peak}


def _valid_questions():
    """Bank questions that can actually be practiced, in sequential order."""
    rows = query('SELECT * FROM questions ORDER BY CAST(id AS INTEGER), id')
    valid = []
    for row in rows:
        item = unpack(row)
        if not item['issue']:
            valid.append(item)
    return valid


def _scope_ids(valid, scope):
    """Ids matching a saved sequential scope, mirroring app.filters()."""
    search = str(scope.get('search') or '').strip().lower()
    ids = []
    for item in valid:
        if search and search not in (item['stem'] or '').lower() and search not in str(item['id']).lower():
            continue
        if scope.get('type') not in (None, '', 'all') and item['qtype'] != scope['type']:
            continue
        if scope.get('category') not in (None, '', 'all') and item['category'] != scope['category']:
            continue
        if scope.get('difficulty') not in (None, '', 'all') and item['difficulty'] != scope['difficulty']:
            continue
        ids.append(item['id'])
    return ids


def _progress(uid):
    """Saved sequential progress as ``[(scope dict, question_id), ...]`` oldest first."""
    rows = query('SELECT scope, question_id FROM sequential_progress WHERE user_id=? ORDER BY rowid', (uid,))
    parsed = []
    for row in rows:
        try:
            scope = json.loads(row['scope'] or '{}')
        except (TypeError, ValueError):
            continue
        if isinstance(scope, dict):
            parsed.append((scope, row['question_id']))
    return parsed


def _resume(uid, valid, progress):
    scope, qid = ({}, None)
    if progress:
        scope, qid = progress[-1]
    else:
        row = query('SELECT current_seq_qid FROM users WHERE id=?', (uid,), one=True)
        if row and row['current_seq_qid']:
            qid = row['current_seq_qid']  # progress saved before per-scope tracking
    ids = _scope_ids(valid, scope)
    _, clauses, params = extra_filters('sequential', uid, scope)
    if clauses:
        allowed = {row['id'] for row in query('SELECT q.id FROM questions q WHERE ' + ' AND '.join(clauses), params)}
        ids = [item for item in ids if item in allowed]
        if not ids:
            return _resume(uid, valid, progress[:-1])
    position = ids.index(qid) + 1 if qid in ids else 0
    labels = [{'key': key, 'label': label, 'value': scope[key]}
              for key, label in SCOPE_LABELS if scope.get(key) and scope[key] != 'all']
    if scope.get('source') in ('wrong', 'favorites'):
        labels.append({'key': 'source', 'label': '范围', 'value': '错题集' if scope['source'] == 'wrong' else '收藏'})
    if scope.get('tag'):
        labels.append({'key': 'tag', 'label': '标签', 'value': scope['tag']})
    return {'scope': scope, 'labels': labels, 'question_id': qid, 'position': position,
            'total': len(ids), 'has_progress': position > 0}


def _categories(uid, valid, progress):
    """Per category progress, accuracy and last sequential position."""
    totals = {row['name']: int(row['n']) for row in query(
        f'SELECT COALESCE(NULLIF(category,""),"{UNCATEGORIZED}") AS name, COUNT(*) AS n '
        'FROM questions GROUP BY 1')}
    attempts = {row['name']: row for row in query(
        f'SELECT COALESCE(NULLIF(q.category,""),"{UNCATEGORIZED}") AS name, COUNT(*) AS n, '
        'ROUND(AVG(h.correct)*100) AS accuracy FROM history h JOIN questions q ON q.id=h.question_id '
        'WHERE h.user_id=? GROUP BY 1', (uid,))}
    answered = {row['name']: int(row['n']) for row in query(
        f'SELECT COALESCE(NULLIF(q.category,""),"{UNCATEGORIZED}") AS name, COUNT(DISTINCT h.question_id) AS n '
        'FROM history h JOIN questions q ON q.id=h.question_id WHERE h.user_id=? GROUP BY 1', (uid,))}
    ids_by_category = {}
    for item in valid:
        ids_by_category.setdefault(item['category'] or UNCATEGORIZED, []).append(item['id'])
    saved = {}
    for scope, qid in progress:
        if list(scope.keys()) == ['category'] and scope['category'] not in (None, '', 'all'):
            saved[scope['category']] = qid
    categories = []
    for name in sorted(totals, key=lambda key: (-totals[key], key)):
        total = totals[name]
        done = answered.get(name, 0)
        row = attempts.get(name) or {}
        ids = ids_by_category.get(name, [])
        qid = saved.get(name)
        position = ids.index(qid) + 1 if qid in ids else 0
        categories.append({
            'name': name,
            'total': total,
            'answered': done,
            'remaining': max(0, total - done),
            'attempts': int(row.get('n') or 0),
            'accuracy': int(row['accuracy']) if row.get('accuracy') is not None else 0,
            'progress': round(100 * done / total) if total else 0,
            'resume': {'position': position, 'total': len(ids)} if position else None,
            'startable': name != UNCATEGORIZED,
        })
    return categories


def _high_freq_wrong(uid):
    rows = query(
        'SELECT q.id, q.stem, r.mistakes, r.streak, '
        '(SELECT COUNT(*) FROM history x WHERE x.user_id=r.user_id AND x.question_id=r.question_id) AS attempts, '
        "strftime('%m-%d %H:%M', h.timestamp, 'localtime') AS last_time "
        'FROM review_status r JOIN questions q ON q.id=r.question_id '
        'LEFT JOIN history h ON h.id=r.last_error '
        'WHERE r.user_id=? AND r.streak<2 ORDER BY r.mistakes DESC, r.last_error DESC LIMIT 8', (uid,))
    for row in rows:
        row['mistakes'] = int(row.get('mistakes') or 0)
        row['attempts'] = int(row.get('attempts') or 0)
        row['stem'] = row.get('stem') or ''
    return rows


def _exam_row(row):
    try:
        total = len(json.loads(row.get('question_ids') or '[]'))
    except (TypeError, ValueError):
        total = 0
    return {
        'id': row['id'],
        'mode': row.get('mode'),
        'mode_label': '限时考试' if row.get('mode') == 'timed' else '模拟考试',
        'started': (row.get('start_time') or '').replace('T', ' ')[:16],
        'score': row.get('score'),
        'total': total,
        'duration': int(row.get('duration') or 0),
        'completed': bool(row.get('completed')),
    }


def _expired(row, now):
    duration = int(row.get('duration') or 0)
    if not duration:
        return False
    try:
        start = datetime.fromisoformat(row.get('start_time') or '')
    except (TypeError, ValueError):
        return False
    return now > start + timedelta(seconds=duration)


def _in_progress(uid, now):
    rows = query('SELECT * FROM exam_sessions WHERE user_id=? AND completed=0 ORDER BY id DESC LIMIT 5', (uid,))
    exams = []
    for row in rows:
        item = _exam_row(row)
        item['expired'] = _expired(row, now)
        exams.append(item)
    return exams


def _exam_stats(uid):
    rows = query('SELECT id,mode,question_ids,start_time,duration,completed,score FROM exam_sessions '
                 'WHERE user_id=? AND completed=1 ORDER BY id DESC LIMIT 8', (uid,))
    stats = query('SELECT COUNT(*) AS n, AVG(COALESCE(score,0)) AS mean, MAX(score) AS best '
                  'FROM exam_sessions WHERE user_id=? AND completed=1', (uid,), one=True)
    return {
        'count': stats['n'],
        'avg': round(stats['mean'] or 0, 1),
        'best': round(stats['best'] or 0, 1),
        'recent': [_exam_row(row) for row in rows],
    }


def dashboard_context(uid):
    """Extra template kwargs for ``dashboard.html`` (home overview and statistics)."""
    now = datetime.now()
    week = _week(uid, now.date())
    trend = _trend(week)
    valid = _valid_questions()
    progress = _progress(uid)
    resume = _resume(uid, valid, progress)
    today_row = week[-1]
    return {
        'summary': _stats(uid),
        'resume': resume,
        'today_stats': {'count': today_row['count'], 'correct': today_row['correct'],
                        'accuracy': today_row['accuracy'] or 0},
        'week': week,
        'week_total': _week_total(week),
        'trend': trend,
        'categories': _categories(uid, valid, progress),
        'difficulty_stats': _difficulty_stats(uid),
        'high_freq_wrong': _high_freq_wrong(uid),
        'in_progress': _in_progress(uid, now),
        'exam_stats': _exam_stats(uid),
    }
