"""EXAM-MASTER: a small, server-rendered question bank and study app."""
import json
import os
import random
import secrets
from datetime import datetime, timedelta
from pathlib import Path
from sqlite3 import Row
from typing import TypedDict

from flask import Flask, Response, abort, flash, g, redirect, render_template, request, session, url_for
from werkzeug.security import check_password_hash, generate_password_hash

from db import (FIELDS, LETTERS, TYPES, UPSERT, close_db, export_csv, get_db, grade,
                import_csv, init_db, parse_question, query, question, unpack)

ROOT = Path(__file__).resolve().parent
COMMENT_LIMIT = 500
COMMENTS_PER_PAGE = 10
app = Flask(__name__)
app.config.update(SECRET_KEY=os.environ.get('SECRET_KEY', 'exam-master-local'),
                  DATABASE=os.environ.get('EXAM_DATABASE', str(ROOT / 'database.db')),
                  SEED_CSV=os.environ.get('EXAM_SEED_CSV', str(ROOT / 'questions.csv')),
                  PERMANENT_SESSION_LIFETIME=timedelta(days=7))
app.config['ALLOW_REGISTRATION'] = os.environ.get('ALLOW_REGISTRATION', '0') == '1'
app.teardown_appcontext(close_db)
with app.app_context():
    init_db()


@app.before_request
def current_user():
    g.user = query('SELECT * FROM users WHERE id=?', (session.get('user_id'),), one=True)
    if request.endpoint and request.endpoint not in ('login', 'register', 'static') and not g.user:
        return redirect(url_for('login'))


@app.context_processor
def shared_context():
    counts = {row['qtype']: row['n'] for row in query('SELECT qtype,COUNT(*) AS n FROM questions GROUP BY qtype')}
    return dict(types=TYPES, letters=LETTERS, today=datetime.now().strftime('%Y年%m月%d日'),
                type_counts={key: counts[key] for key in TYPES if key in counts}, bank_total=sum(counts.values()),
                allow_registration=app.config['ALLOW_REGISTRATION'])


@app.route('/login', methods=['GET', 'POST'], endpoint='login')
@app.route('/register', methods=['GET', 'POST'], endpoint='register')
def auth():
    register = request.endpoint == 'register'
    if register and not app.config['ALLOW_REGISTRATION']:
        flash('注册已关闭，请联系管理员开通账号。', 'error')
        return redirect(url_for('login'))
    error = None
    if request.method == 'POST':
        name, password = request.form.get('username', '').strip(), request.form.get('password', '')
        user = query('SELECT * FROM users WHERE username=?', (name,), one=True)
        if not name or not password:
            error = '请填写用户名和密码。'
        elif register:
            if user:
                error = '这个用户名已被使用。'
            elif len(password) < 6 or password != request.form.get('confirm_password'):
                error = '密码至少 6 位，两次输入需要一致。'
            else:
                with get_db() as conn:
                    conn.execute('INSERT INTO users (username,password_hash) VALUES (?,?)',
                                 (name, generate_password_hash(password)))
                flash('账号已创建，请登录。', 'success')
                return redirect(url_for('login'))
        elif user and check_password_hash(user['password_hash'], password):
            session['user_id'] = user['id']
            session['comment_token'] = secrets.token_urlsafe(32)
            session.permanent = True
            return redirect(url_for('index'))
        else:
            error = '用户名或密码不正确。'
    return render_template('auth.html', register=register, error=error), 400 if error else 200


@app.get('/logout')
def logout():
    session.clear()
    return redirect(url_for('login'))


def filters(scope='all'):
    from library import base_clauses, extra_filters
    values = {key: request.values.get(key, '').strip() for key in ('search', 'type', 'category', 'difficulty')}
    values['search'] = values['search'] or request.values.get('query', '').strip()
    clauses, params = base_clauses(values)
    if scope == 'wrong':
        clauses.append('q.id IN (SELECT question_id FROM review_status WHERE user_id=? AND streak<2)')
        params.append(g.user['id'])
    elif scope == 'favorites':
        clauses.append('EXISTS (SELECT 1 FROM favorites h WHERE h.question_id=q.id AND h.user_id=?)')
        params.append(g.user['id'])
    extra, conditions, arguments = extra_filters(scope, g.user['id'])
    values.update(extra)
    clauses.extend(conditions)
    params.extend(arguments)
    return values, (' WHERE ' + ' AND '.join(clauses) if clauses else ''), params


def choices():
    return {key: [row['value'] for row in query(f'SELECT DISTINCT {key} AS value FROM questions '
                                               f'WHERE {key} IS NOT NULL AND {key}!="" ORDER BY {key}')]
            for key in ('category', 'difficulty')}


def question_list(scope='all'):
    values, where, params = filters(scope)
    total = query('SELECT COUNT(*) AS n FROM questions q' + where, params, one=True)['n']
    pages = max(1, (total + 19) // 20)
    page = min(max(1, request.args.get('page', 1, type=int)), pages)
    rows = query('SELECT q.*, f.tag, f.id IS NOT NULL AS favorite FROM questions q '
                 'LEFT JOIN favorites f ON f.question_id=q.id AND f.user_id=?' + where +
                 ' ORDER BY CAST(q.id AS INTEGER), q.id LIMIT 20 OFFSET ?',
                 [g.user['id'], *params, (page - 1) * 20])
    from library import library_context
    questions = [unpack(row) for row in rows]
    return render_template('questions.html', questions=questions, scope=scope,
                           **library_context(scope, g.user['id'], questions),
                           total=total, page=page, pages=pages, filters=values, choices=choices(),
                           incomplete=total - len(practice_ids(scope)))


@app.get('/questions')
def questions():
    return question_list()


@app.get('/favorites')
def favorites():
    return question_list('favorites')


@app.get('/wrong')
def wrong():
    return question_list('wrong')


@app.route('/questions/new', methods=['GET', 'POST'])
@app.route('/questions/<path:qid>/edit', methods=['GET', 'POST'])
def edit_question(qid=None):
    used_ids = {row['id'] for row in query('SELECT id FROM questions UNION SELECT question_id FROM history '
                                         'UNION SELECT value FROM exam_sessions,json_each(question_ids)')} if not qid else set()
    row = question(qid) if qid else dict(id=str(max((int(value) for value in used_ids if value.isdecimal()), default=0) + 1),
                                       stem='', answer='', options={}, qtype=TYPES[0],
                                       category='', difficulty='无', explanation='')
    if row is None:
        abort(404)
    error = None
    if request.method == 'POST':
        try:
            data = parse_question(dict(request.form) | ({'id': qid} if qid else {}))
            if not qid and data['id'] in used_ids:
                raise ValueError('这个题号已用于题目或学习记录，请使用新题号；修改已有题目请使用编辑。')
            with get_db() as conn:
                conn.execute(UPSERT, tuple(data[key] for key in FIELDS))
            flash('题目已保存。', 'success')
            return redirect(url_for('questions'))
        except ValueError as exc:
            error = str(exc)
            row = dict(request.form) | {'id': qid or request.form.get('id', ''),
                                       'options': {key: request.form.get(key, '') for key in LETTERS}}
    return render_template('edit.html', question=row, editing=bool(qid), error=error, choices=choices()), 400 if error else 200


@app.post('/questions/<path:qid>/delete')
def delete_question(qid):
    with get_db() as conn:
        conn.execute('DELETE FROM questions WHERE id=?', (qid,))
        conn.execute('DELETE FROM favorites WHERE question_id=?', (qid,))
        conn.execute('DELETE FROM comments WHERE question_id=?', (qid,))
        conn.execute('DELETE FROM study_progress WHERE question_id=?', (qid,))
        conn.execute('UPDATE users SET current_seq_qid=NULL WHERE current_seq_qid=?', (qid,))
    flash('题目已删除，已有答题记录仍保留。', 'success')
    return redirect(url_for('questions'))


@app.route('/questions/import', methods=['GET', 'POST'])
def import_questions():
    error = None
    if request.method == 'POST':
        try:
            upload = request.files.get('file')
            if not upload or not upload.filename:
                raise ValueError('请选择 CSV 文件。')
            added, updated = import_csv(upload.read().decode('utf-8-sig'))
            flash(f'导入完成：新增 {added} 题，更新 {updated} 题。', 'success')
            return redirect(url_for('questions'))
        except (ValueError, UnicodeError) as exc:
            error = '请使用 UTF-8 编码的 CSV 文件。' if isinstance(exc, UnicodeError) else str(exc)
    return render_template('import.html', error=error), 400 if error else 200


@app.get('/questions/export')
def export_questions():
    if request.args.get('template'):
        return Response(export_csv([]), mimetype='text/csv',
                        headers={'Content-Disposition': 'attachment; filename=question-template.csv'})
    _, where, params = filters(request.args.get('scope', 'all'))
    rows = query('SELECT q.* FROM questions q' + where + ' ORDER BY CAST(q.id AS INTEGER),q.id', params)
    return Response(export_csv(rows), mimetype='text/csv',
                    headers={'Content-Disposition': 'attachment; filename=questions.csv'})


@app.get('/', endpoint='index')
@app.get('/statistics', endpoint='statistics')
def index():
    from dashboard_data import dashboard_context
    return render_template('dashboard.html', **dashboard_context(g.user['id']))


@app.get('/history')
def history():
    total = query('SELECT COUNT(*) AS n FROM history WHERE user_id=?', (g.user['id'],), one=True)['n']
    pages = max(1, (total + 19) // 20)
    page = min(max(1, request.args.get('page', 1, type=int)), pages)
    rows = query('SELECT h.*,q.stem,datetime(h.timestamp,"localtime") AS display_time FROM history h '
                 'LEFT JOIN questions q ON q.id=h.question_id WHERE h.user_id=? ORDER BY h.id DESC LIMIT 20 OFFSET ?',
                 (g.user['id'], (page - 1) * 20))
    return render_template('history.html', history=rows, total=total, page=page, pages=pages)


@app.post('/reset_history')
def reset_history():
    with get_db() as conn:
        conn.execute('DELETE FROM history WHERE user_id=?', (g.user['id'],))
        conn.execute('DELETE FROM sequential_progress WHERE user_id=?', (g.user['id'],))
        conn.execute('UPDATE users SET current_seq_qid=NULL WHERE id=?', (g.user['id'],))
    flash('答题历史与顺序进度已重置。', 'success')
    return redirect(url_for('index'))


def practice_ids(mode):
    if mode == 'wrong':
        _, where, params = filters(mode)
        if 'exam_id' in request.args:
            exam_row = query('SELECT paper FROM exam_sessions WHERE id=? AND user_id=? AND completed=1',
                             (request.args['exam_id'], g.user['id']), one=True)
            if not exam_row:
                abort(404)
            where += " AND q.id IN (SELECT json_extract(value,'$.id') FROM json_each(?) WHERE json_extract(value,'$.correct')=0)"
            params.append(exam_row['paper'] or '[]')
        rows = query('SELECT q.* FROM questions q JOIN review_status r ON r.question_id=q.id '
                     'AND r.user_id=? AND r.streak<2' + where + ' ORDER BY r.last_attempt', [g.user['id'], *params])
        return [row['id'] for row in rows if not unpack(row)['issue']]
    _, where, params = filters(mode)
    return [row['id'] for row in query('SELECT q.* FROM questions q' + where +
                                      ' ORDER BY CAST(q.id AS INTEGER),q.id', params) if not unpack(row)['issue']]


def active_filters(mode):
    values, _, _ = filters(mode)
    if mode == 'wrong' and 'exam_id' in request.args:
        values['exam_id'] = request.args['exam_id']
    if mode == 'favorites':
        # 本轮以开始时的个人答题记录为界，避免在 cookie 中保存整套题号。
        marker = request.args.get('since', type=int)
        if marker is None or not 0 <= marker < 2**63:
            marker = query('SELECT coalesce(max(id),0) n FROM history WHERE user_id=?',
                           (g.user['id'],), one=True)['n']
        values['since'] = str(marker)
    if mode == 'sequential' and request.args.get('unanswered') == '1':
        values['unanswered'] = '1'
    return {key: value for key, value in values.items() if value}


def round_remaining(ids, scope, uid):
    done = {row['question_id'] for row in query('SELECT DISTINCT question_id FROM history WHERE user_id=? AND id>?',
                                                 (uid, scope.get('since', 0)))}
    return [item for item in ids if item not in done]


def latest_answers(uid, ids):
    rows = query('SELECT question_id,correct FROM history WHERE id IN '
                 '(SELECT MAX(id) FROM history WHERE user_id=? GROUP BY question_id)', (uid,))
    allowed = set(ids)
    return {r['question_id']: r['correct'] for r in rows if r['question_id'] in allowed}


def save_progress(conn, uid, scope, qid):
    if qid is not None:
        conn.execute('INSERT OR REPLACE INTO sequential_progress (user_id,scope,question_id) VALUES (?,?,?)',
                     (uid, json.dumps(scope, sort_keys=True), qid))
        conn.execute('UPDATE users SET current_seq_qid=? WHERE id=?', (qid, uid))


@app.get('/practice/<mode>')
def practice(mode):
    if mode not in ('random', 'sequential', 'study', 'wrong', 'favorites'):
        abort(404)
    ids = practice_ids(mode)
    scope = active_filters(mode)
    uid = g.user['id']
    if mode == 'favorites' or scope.get('unanswered'):
        ids = round_remaining(ids, scope, uid)
    if not ids:
        return render_template('question.html', question=None, mode=mode, choices=choices(), practice_filters=scope)
    if mode in ('sequential', 'study') and request.args.get('start'):
        start = request.args.get('start', type=int)
        if not start or not 1 <= start <= len(ids):
            flash(f'起始序号无效，请输入 1 到 {len(ids)} 之间的整数。', 'error')
            return redirect(url_for('practice', mode=mode, **scope))
        qid = ids[start - 1]
    elif scope.get('unanswered'):
        qid = ids[0]
    elif mode == 'study':
        saved = query('SELECT question_id FROM study_progress WHERE user_id=? AND scope=?',
                      (uid, json.dumps(scope, sort_keys=True)), one=True)
        qid = saved['question_id'] if saved and saved['question_id'] in ids else ids[0]
    elif mode == 'sequential':
        saved = query('SELECT question_id FROM sequential_progress WHERE user_id=? AND scope=?',
                      (uid, json.dumps(scope, sort_keys=True)), one=True)
        qid = saved['question_id'] if saved else None
        if not scope and not saved and not query('SELECT 1 FROM sequential_progress WHERE user_id=?', (uid,), one=True):
            qid = g.user['current_seq_qid']  # 升级前的全库进度
        if qid not in ids:
            qid = ids[0]
    elif mode == 'random':
        answered = {row['question_id'] for row in query('SELECT DISTINCT question_id FROM history WHERE user_id=?', (uid,))}
        candidates = [item for item in ids if item != request.args.get('previous')] or ids
        qid = random.choice([item for item in candidates if item not in answered] or candidates)
    else:
        candidates = [item for item in ids if item != request.args.get('previous')] or ids
        qid = candidates[0] if mode == 'wrong' else random.choice(candidates)
    return redirect(url_for('show_question', qid=qid, mode=mode, **scope))


@app.route('/question/<path:qid>', methods=['GET', 'POST'])
def show_question(qid, mode=None):
    mode = mode or request.args.get('mode', 'single')
    if mode == 'study' and request.method == 'POST':
        abort(405, valid_methods=['GET', 'HEAD'])
    row = question(qid)
    if row is None:
        abort(404)
    uid = g.user['id']
    ids = practice_ids(mode)
    practice_filters = active_filters(mode)
    if mode == 'study':
        if qid not in ids:
            return redirect(url_for('practice', mode=mode, **practice_filters))
        with get_db() as conn:
            conn.execute('INSERT OR REPLACE INTO study_progress (user_id,scope,question_id) VALUES (?,?,?)',
                         (uid, json.dumps(practice_filters, sort_keys=True), qid))
    latest = latest_answers(uid, ids)
    remaining = round_remaining(ids, practice_filters, uid) if mode == 'favorites' else [i for i in ids if i not in latest]
    result = None
    if mode != 'study' and request.args.get('attempt'):
        result = query('SELECT * FROM history WHERE id=? AND user_id=? AND question_id=?',
                       (request.args['attempt'], uid, qid), one=True)
    start = ids.index(qid) + 1 if qid in ids else 0
    next_id = ids[start % len(ids)] if start else None
    scope = {k: v for k, v in practice_filters.items() if k not in ('since', 'unanswered')}
    # A correct answer or removing a star can retire the current item before
    # the result page loads. Continue in bank order instead of restarting.
    if mode == 'sequential' and not start and ids:
        after = {r['id'] for r in query('SELECT id FROM questions WHERE (CAST(id AS INTEGER),id) > (CAST(? AS INTEGER),?)', (qid, qid))}
        next_id = next((item for item in ids if item in after), None)
    if practice_filters.get('unanswered'):
        pending = set(remaining) - {qid}
        next_id = next((i for i in ids[start:] + ids[:start] if i in pending), None)
    if request.method == 'POST':
        if row['issue']:
            flash('请先在题库管理中补全这道题。', 'error')
            return redirect(url_for('edit_question', qid=qid))
        answer, correct = grade(row, request.form.getlist('answer'))
        if not answer:
            flash('请先填写或选择答案。', 'error')
            return redirect(url_for('show_question', qid=qid, mode=mode, **practice_filters))
        with get_db() as conn:
            attempt = conn.execute('INSERT INTO history (user_id,question_id,user_answer,correct) VALUES (?,?,?,?)',
                                   (uid, qid, answer, correct)).lastrowid
            if mode == 'sequential':
                save_progress(conn, uid, scope, next_id)
        return redirect(url_for('show_question', qid=qid, mode=mode, attempt=attempt, **practice_filters))
    if mode == 'sequential' and not result:
        with get_db() as conn:
            if start:
                save_progress(conn, uid, scope, qid)
    favorite = query('SELECT * FROM favorites WHERE user_id=? AND question_id=?', (uid, qid), one=True)
    if mode in ('sequential', 'study') and next_id:
        next_url = url_for('show_question', qid=next_id, mode=mode, **practice_filters)
    else:
        next_url = url_for('practice', mode=mode if mode != 'single' else 'random', previous=qid, **practice_filters)
    review = None
    if result or mode == 'wrong':
        review = query('SELECT * FROM review_status WHERE user_id=? AND question_id=?', (uid, qid), one=True)
    if mode == 'wrong' and not ids:
        next_url = url_for('wrong', **practice_filters)
    finished = bool(result) and (
        (mode == 'sequential' and (not next_id or (not practice_filters.get('unanswered') and start == len(ids))))
        or (mode == 'favorites' and not remaining) or (mode == 'wrong' and not ids))
    starred = {item['question_id'] for item in query('SELECT question_id FROM favorites WHERE user_id=?', (uid,))}
    return render_template('question.html', question=row, mode=mode, result=result, favorite=favorite,
                           ids=ids, latest=latest, starred=starred, remaining=remaining, scope=scope,
                           finished=finished, right=sum(latest.values()),
                           next_url=next_url, position=start or 1, review=review,
                           total=len(ids), answered=len(latest), practice_filters=practice_filters,
                           discussion=discussion_for(qid) if result or mode == 'study' else None,
                           choices=choices() if mode in ('sequential', 'study', 'random') else {})


@app.route('/sequential/<path:qid>', methods=['GET', 'POST'])
def sequential_question(qid):
    return show_question(qid, 'sequential')


class Discussion(TypedDict):
    rows: list[Row]
    total: int
    page: int
    pages: int
    limit: int


def discussion_for(qid: str) -> Discussion:
    """按题号分页读取共享评论。"""
    if 'comment_token' not in session:
        session['comment_token'] = secrets.token_urlsafe(32)
    total: int = query('SELECT COUNT(*) AS n FROM comments WHERE question_id=?', (qid,), one=True)['n']
    pages: int = max(1, (total + COMMENTS_PER_PAGE - 1) // COMMENTS_PER_PAGE)
    page: int = min(pages, max(1, request.args.get('comments_page', 1, type=int)))
    rows: list[Row] = get_db().execute(
        "SELECT c.id,c.user_id,c.body,u.username,datetime(c.created_at,'localtime') AS display_time "
        "FROM comments c JOIN users u ON u.id=c.user_id WHERE c.question_id=? "
        "ORDER BY c.id DESC LIMIT ? OFFSET ?", (qid, COMMENTS_PER_PAGE, (page - 1) * COMMENTS_PER_PAGE)
    ).fetchall()
    return Discussion(rows=rows, total=total, page=page, pages=pages, limit=COMMENT_LIMIT)


@app.get('/comments/view/<path:qid>')
def question_comments(qid: str) -> str:
    """只返回评论区，查看或发布时保留页面上的答案和考试计时。"""
    if not query('SELECT 1 FROM questions WHERE id=?', (qid,), one=True):
        abort(404)
    return render_template('_comments.html', discussion=discussion_for(qid), view={'qid': qid})


def comment_destination(qid: str) -> str:
    """校验会话并在站内重建原题链接，保留练习范围和本次判分结果。"""
    token: str = request.form.get('comment_token', '')
    if not token or not secrets.compare_digest(token.encode(), session.get('comment_token', '').encode()):
        abort(403, '页面已过期，请刷新后重新评论。')
    if request.headers.get('X-Comment-Panel') == '1':
        return url_for('question_comments', qid=qid, comments_page=request.args.get('comments_page', type=int))
    mode: str = request.args.get('mode', 'single')
    return url_for('show_question', qid=qid, mode=mode, attempt=request.args.get('attempt'),
                   comments_page=request.args.get('comments_page', type=int), _anchor='comments',
                   **active_filters(mode))


@app.post('/comments/add/<path:qid>')
def add_comment(qid: str) -> Response:
    destination: str = comment_destination(qid)
    body: str = request.form.get('body', '').strip()
    if not 1 <= len(body) <= COMMENT_LIMIT or '\x00' in body:
        abort(400, f'评论需填写 1 至 {COMMENT_LIMIT} 个有效字符。')
    with get_db() as conn:
        if not conn.execute('INSERT INTO comments (question_id,user_id,body) '
                            'SELECT id,?,? FROM questions WHERE id=?', (g.user['id'], body, qid)).rowcount:
            abort(404)
    return redirect(destination)


@app.post('/comments/delete/<int:comment_id>/<path:qid>')
def delete_comment(comment_id: int, qid: str) -> Response:
    destination: str = comment_destination(qid)
    with get_db() as conn:
        if not conn.execute('DELETE FROM comments WHERE id=? AND question_id=? AND user_id=?',
                            (str(comment_id), qid, g.user['id'])).rowcount:
            abort(404)
    return redirect(destination)


@app.post('/favorite/<path:qid>', endpoint='favorite')
@app.post('/unfavorite/<path:qid>', endpoint='unfavorite')
@app.post('/update_tag/<path:qid>', endpoint='update_tag')
def bookmark(qid):
    if question(qid) is None:
        abort(404)
    with get_db() as conn:
        if request.endpoint == 'unfavorite':
            conn.execute('DELETE FROM favorites WHERE user_id=? AND question_id=?', (g.user['id'], qid))
        else:
            conn.execute('INSERT INTO favorites (user_id,question_id,tag) VALUES (?,?,?) '
                         'ON CONFLICT(user_id,question_id) DO UPDATE SET tag=excluded.tag',
                         (g.user['id'], qid, request.form.get('tag', '')))
    if request.headers.get('Accept') == 'application/json':
        return {'favorite': request.endpoint != 'unfavorite'}
    return redirect(request.form.get('next') or url_for('show_question', qid=qid))


@app.get('/modes')
def modes():
    return render_template('modes.html', total=query('SELECT COUNT(*) AS n FROM questions', one=True)['n'], choices=choices())


@app.post('/start_exam', endpoint='start_exam')
@app.post('/start_timed_mode', endpoint='start_timed_mode')
def start_exam():
    timed = request.endpoint == 'start_timed_mode' or request.form.get('mode') == 'timed'
    count = request.form.get('question_count', 10, type=int)
    minutes = request.form.get('duration', 10, type=int) if timed else 0
    if count < 1 or (timed and minutes < 1):
        flash('题量和限时需要大于 0。', 'error')
        return redirect(url_for('modes'))
    _, where, params = filters()
    available = [unpack(row) for row in query('SELECT q.* FROM questions q' + where, params) if not unpack(row)['issue']]
    paper = random.sample(available, min(count, len(available)))
    if not paper:
        flash('当前条件下没有题目，请先添加题目或调整筛选。', 'error')
        return redirect(url_for('modes'))
    with get_db() as conn:
        exam_id = conn.execute('INSERT INTO exam_sessions (user_id,mode,question_ids,start_time,duration,paper) VALUES (?,?,?,?,?,?)',
                              (g.user['id'], 'timed' if timed else 'exam', json.dumps([q['id'] for q in paper]),
                               datetime.now().isoformat(timespec='seconds'), minutes * 60,
                               json.dumps(paper, ensure_ascii=False))).lastrowid
    session['current_exam_id'] = exam_id
    return redirect(url_for('exam', exam_id=exam_id))


@app.route('/exam/<int:exam_id>', methods=['GET', 'POST'])
def exam(exam_id):
    record = query('SELECT * FROM exam_sessions WHERE id=? AND user_id=?', (exam_id, g.user['id']), one=True)
    if record is None:
        abort(404)
    paper = json.loads(record['paper'] or '[]')
    legacy = not paper and record['completed']
    if not paper and not record['completed']:
        paper = [row for qid in json.loads(record['question_ids']) if (row := question(qid))]
    if request.method == 'POST' and not record['completed']:
        for row in paper:
            row['user_answer'], row['correct'] = grade(row, request.form.getlist('answer_' + row['id']))
        score = round(100 * sum(row['correct'] for row in paper) / len(paper), 1) if paper else 0
        with get_db() as conn:
            changed = conn.execute('UPDATE exam_sessions SET completed=1,score=?,paper=? WHERE id=? AND completed=0',
                                   (score, json.dumps(paper, ensure_ascii=False), exam_id)).rowcount
            if changed:
                conn.executemany('INSERT INTO history (user_id,question_id,user_answer,correct) VALUES (?,?,?,?)',
                                 [(g.user['id'], row['id'], row['user_answer'], row['correct']) for row in paper])
        if session.get('current_exam_id') == exam_id:
            session.pop('current_exam_id', None)
        return redirect(url_for('exam', exam_id=exam_id))
    deadline = (datetime.fromisoformat(record['start_time']) + timedelta(seconds=record['duration'])).timestamp() * 1000 if record['duration'] else 0
    # 旧试卷保留题目快照，题号已被其他题目占用时不能串到新题的评论。
    current_stems = {row['id']: row['stem'] for row in query(
        'SELECT id,stem FROM questions WHERE id IN (SELECT value FROM json_each(?))', (record['question_ids'],))}
    return render_template('exam.html', exam=record, questions=paper, deadline=deadline, legacy=legacy,
                           current_stems=current_stems)


@app.route('/exam', methods=['GET'])
@app.route('/timed_mode', methods=['GET'])
@app.route('/submit_exam', methods=['POST'])
@app.route('/submit_timed_mode', methods=['GET', 'POST'])
def current_exam():
    exam_id = session.get('current_exam_id')
    if exam_id and request.method == 'POST':
        return exam(exam_id)
    return redirect(url_for('exam', exam_id=exam_id) if exam_id else url_for('modes'))


@app.route('/browse')
@app.route('/search', methods=['GET', 'POST'])
@app.route('/filter', methods=['GET', 'POST'])
def old_list():
    return redirect(url_for('questions', **request.values))


@app.get('/random')
@app.get('/sequential_start')
@app.get('/only_wrong')
def old_practice():
    return practice({'/random': 'random', '/sequential_start': 'sequential', '/only_wrong': 'wrong'}[request.path])


@app.errorhandler(404)
def not_found(error):
    return render_template('error.html'), 404


if __name__ == '__main__':
    app.run(host='0.0.0.0', port=int(os.environ.get('PORT', 32220)), debug=os.environ.get('FLASK_DEBUG') == '1')
