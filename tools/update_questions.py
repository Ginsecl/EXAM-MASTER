#!/usr/bin/env python3
"""整库同步：先 --dry-run，核对后再去掉它。正式更新时暂停服务写入。

python tools/update_questions.py --dry-run
python tools/update_questions.py --map 12=15 --map 17=17 --dry-run
python tools/update_questions.py --prune --drop 23 --dry-run

--map 明确指定同一道题；--drop 明确放弃旧题身份。--prune 允许清理
删除题目及孤儿关联。已交卷快照不改动；影响未交卷试题的变更会被拒绝。
"""
import argparse
import json
import os
import re
import sqlite3
import sys
import time
from collections import defaultdict
from contextlib import closing
from dataclasses import dataclass
from difflib import SequenceMatcher
from pathlib import Path
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

# 不导入 app：仅导入它也会初始化数据库，破坏只读预览。
from db import FIELDS, UPSERT, parse_csv  # noqa: E402

LINKS = (('history', 'question_id'), ('favorites', 'question_id'),
         ('sequential_progress', 'question_id'), ('users', 'current_seq_qid'))


def question_links(conn: sqlite3.Connection) -> tuple[tuple[str, str], ...]:
    """兼容尚未启动新版服务的旧库，预览时不建表。"""
    tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    return LINKS + tuple((name, 'question_id') for name in ('comments', 'study_progress') if name in tables)


FENCE = re.compile(r'^ {0,3}```[ \t]*[\w+#.-]*[ \t]*\n(.*?)^ {0,3}```[ \t]*$', re.M | re.S)
INLINE = re.compile(r'(?<!`)`([^`\n]+)`(?!`)')
# 保留字符串字面量、标识符边界及操作符，不能把 "a b" 与 "ab" 合并。
TOKEN = re.compile(r'''"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|[a-zA-Z0-9_$]+|\+\+|--|==|!=|<=|>=|&&|\|\||//|/\*|\*/|\S''')


def norm(text):
    text = (text or '').replace('\r\n', '\n').replace('\r', '\n')
    parts = []
    offset = 0
    for match in FENCE.finditer(text):
        parts.extend((INLINE.sub(r'\1', text[offset:match.start()]), match[1]))
        offset = match.end()
    parts.append(INLINE.sub(r'\1', text[offset:]))
    return tuple(TOKEN.findall(''.join(parts)))


def identity(row):
    options = json.loads(row['options'] or '{}')
    return (norm(row['stem']), row['qtype'], row['answer'],
            tuple(sorted((key, norm(value)) for key, value in options.items())))


def load_bank(conn):
    return {row['id']: dict(row) for row in conn.execute('SELECT * FROM questions')}


@dataclass
class Plan:
    moves: dict
    deleted: set
    added: set
    changed: set
    formatted: set
    orphans: set
    errors: list


def build_plan(old, new, args):
    pairs = {}
    errors = []
    dropped = set(args.drop)
    if not dropped <= old.keys() or (dropped and not args.prune):
        raise ValueError('--drop 只接受存在的旧题号，并且必须配合 --prune')
    if any(i in new and identity(old[i]) == identity(new[i]) for i in dropped):
        raise ValueError('--drop 指向未变化的题目，已阻止重复清理')
    for entry in args.map:
        src, sep, dst = entry.partition('=')
        if not sep or src not in old or dst not in new or src in dropped:
            raise ValueError(f'无效映射：{entry}，请使用 --map 旧题号=新题号')
        if src in pairs or dst in pairs.values():
            raise ValueError(f'映射必须一一对应：{entry}')
        pairs[src] = dst

    # 优先锁定原位不变题；剩余内容指纹必须在两边均唯一。
    source = {i: identity(row) for i, row in old.items()}
    target = {i: identity(row) for i, row in new.items()}
    used = set(pairs.values())
    for i in (source.keys() & target.keys()) - used - dropped - pairs.keys():
        if source[i] == target[i]:
            pairs[i] = i
            used.add(i)
    left, right = defaultdict(list), defaultdict(list)
    for i in source.keys() - pairs.keys() - dropped:
        left[source[i]].append(i)
    for i in target.keys() - used:
        right[target[i]].append(i)
    for key in left.keys() & right.keys():
        if len(left[key]) == len(right[key]) == 1:
            pairs[left[key][0]] = right[key][0]
        else:
            errors.append(f'重复内容：旧题 {sorted(left[key])}，新题 {sorted(right[key])}，请用 --map 明确对应关系')

    deleted = old.keys() - pairs.keys()
    added = new.keys() - set(pairs.values())
    # 相似度仅用来推荐候选，永远不写入映射。即使 --prune 也不自动处理歧义。
    for src in sorted(deleted - dropped):
        candidates = []
        for dst in added:
            if src == dst or source[src][0] == target[dst][0]:
                candidates.append(dst)
            elif old[src]['qtype'] == new[dst]['qtype']:
                matcher = SequenceMatcher(None, old[src]['stem'], new[dst]['stem'])
                if matcher.quick_ratio() >= .6 and matcher.ratio() >= .6:
                    candidates.append(dst)
        if candidates:
            errors.append(f'旧题 {src} 待确认，候选 {sorted(candidates)[:8]}：请 --map 或 --prune --drop {src}')
    if deleted and not args.prune:
        errors.append('存在删除，请核对后使用 --prune；默认不删除题目或用户记录')

    moves = {src: dst for src, dst in pairs.items() if src != dst}
    changed, formatted = set(), set()
    for src, dst in pairs.items():
        a, b = old[src], new[dst]
        if any(a[k] != b[k] for k in FIELDS[1:]):
            if (source[src] == target[dst] and norm(a['explanation']) == norm(b['explanation'])
                    and a['category'] == b['category'] and a['difficulty'] == b['difficulty']):
                formatted.add(dst)
            else:
                changed.add(dst)
    return Plan(moves, deleted, added, changed, formatted, set(), errors)


def check_links(conn, plan, old, new, prune):
    for table, column in question_links(conn):
        rows = conn.execute(f'SELECT DISTINCT {column} FROM {table} WHERE {column} IS NOT NULL '
                            f'AND {column} NOT IN (SELECT id FROM questions)')
        plan.orphans.update(row[0] for row in rows)
    if not prune and plan.orphans & new.keys():
        plan.errors.append('新题号与历史孤儿记录冲突，请先核对 --prune 预览')
    # 解析、分类、难度不参与判分，不应因这些变更中断考试。
    affected = plan.deleted | plan.moves.keys() | plan.added | set(plan.moves.values())
    affected.update(i for i in plan.changed if i in old and identity(old[i]) != identity(new[i]))
    for row in conn.execute('SELECT id,question_ids,paper FROM exam_sessions WHERE completed=0'):
        ids = set(map(str, json.loads(row['question_ids'])))
        ids.update(str(q['id']) for q in json.loads(row['paper'] or '[]'))
        if ids & affected:
            plan.errors.append(f'未交卷考试 {row["id"]} 涉及变更题号，请先结束考试')
    return plan.deleted | plan.orphans if prune else set()


def show_plan(conn, plan, remove, total):
    unchanged = total - len(plan.added | plan.changed | plan.formatted | set(plan.moves.values()))
    risk = '已拦截' if plan.errors else '涉及删除' if remove else '需核对' if plan.moves or plan.changed else '低'
    print(f'原题库 {total - len(plan.added) + len(plan.deleted)} 题，风险：{risk}，无变化 {unchanged} 题')
    print(f'目标 {total} 题；新增 {len(plan.added)}，仅格式 {len(plan.formatted)}，'
          f'内容或属性更新 {len(plan.changed)}，重编号 {len(plan.moves)}，删除 {len(plan.deleted)}')
    for label, items in [('重编号', [f'{a}→{b}' for a, b in plan.moves.items()]), ('内容或属性更新', plan.changed),
                         ('删除题号', plan.deleted), ('孤儿题号', plan.orphans)]:
        if items:
            values = sorted(items)
            if items is plan.changed and len(values) > 20:
                values = values[:20] + [f'…共 {len(items)} 题']
            print(label + '：' + '，'.join(values))
    if remove:
        for table, column in question_links(conn):
            count = sum(n for qid, n in conn.execute(f'SELECT {column},COUNT(*) FROM {table} GROUP BY {column}')
                        if qid in remove)
            print(f'将清理 {table}：{count} 条')
    if plan.errors:
        raise ValueError('\n'.join(plan.errors))


def apply_plan(conn, plan, new, remove):
    # 先删除旧所有者，再经临时 ID 交换；保留原记录主键、收藏标签、进度 rowid 和创建时间。
    conn.executemany('DELETE FROM questions WHERE id=?', [(i,) for i in plan.deleted])
    links = question_links(conn)
    for table, column in links:
        action = 'UPDATE users SET current_seq_qid=NULL' if table == 'users' else f'DELETE FROM {table}'
        conn.executemany(f'{action} WHERE {column}=?', [(i,) for i in remove])
    if plan.moves:
        prefix = uuid4().hex + ':'
        for table, column in (*links, ('questions', 'id')):
            sql = f'UPDATE {table} SET {column}=? WHERE {column}=?'
            conn.executemany(sql, [(prefix + dst, src) for src, dst in plan.moves.items()])
            conn.executemany(sql, [(dst, prefix + dst) for dst in plan.moves.values()])
    writes = plan.added | plan.changed | plan.formatted
    conn.executemany(UPSERT, [tuple(row[key] for key in FIELDS) for i, row in new.items() if i in writes])
    actual = load_bank(conn)
    if actual.keys() != new.keys() or any(actual[i][k] != row[k] for i, row in new.items() for k in FIELDS):
        raise ValueError('更新后题库与 CSV 不一致')
    for table, column in links:
        dangling = {r[0] for r in conn.execute(f'SELECT DISTINCT {column} FROM {table} WHERE {column} IS NOT NULL '
                                               f'AND {column} NOT IN (SELECT id FROM questions)')}
        if dangling - (plan.orphans - remove):
            raise ValueError(f'{table} 关联校验失败')
    if conn.execute('PRAGMA integrity_check').fetchone()[0] != 'ok':
        raise ValueError('数据库完整性检查失败')


def backup_database(path):
    stamp = time.strftime('%Y%m%d_%H%M%S', time.localtime(time.time()))
    base = f'{path.name}.bak.{stamp}'
    backup = path.with_name(base)
    index = 0
    while True:
        try:
            backup.touch(mode=0o600, exist_ok=False)
            break
        except FileExistsError:
            index += 1
            backup = path.with_name(f'{base}_{index}')
    try:
        # 主连接已持有写锁，另用只读连接做一致性快照（包括 WAL）。
        with closing(sqlite3.connect(path.as_uri() + '?mode=ro', uri=True)) as src, \
                closing(sqlite3.connect(backup)) as dest:
            src.backup(dest)
            if dest.execute('PRAGMA integrity_check').fetchone()[0] != 'ok':
                raise ValueError('备份校验未通过')
    except BaseException:
        backup.unlink(missing_ok=True)
        raise
    return backup


def run(args):
    path = args.database.resolve(strict=True)
    with args.csv.open(encoding='utf-8-sig', newline='') as file:
        new = {row['id']: row for row in parse_csv(file.read(), strict=True)}
    mode = 'ro' if args.dry_run else 'rw'
    with closing(sqlite3.connect(path.as_uri() + '?mode=' + mode, uri=True)) as conn:
        conn.row_factory = sqlite3.Row
        conn.execute('BEGIN' if args.dry_run else 'BEGIN IMMEDIATE')
        old = load_bank(conn)
        plan = build_plan(old, new, args)
        remove = check_links(conn, plan, old, new, args.prune)
        show_plan(conn, plan, remove, len(new))
        if args.dry_run:
            print('仅预览，未写入数据库。')
            return
        if not (plan.moves or plan.added or plan.changed or plan.formatted or remove):
            print('无需更新。')
            return
        backup = backup_database(path)
        try:
            with conn:
                apply_plan(conn, plan, new, remove)
        except BaseException:
            print('更新失败，保留备份：', backup, file=sys.stderr)
            raise
        print('更新完成，已校验并提交。')
        if args.keep_backup:
            print('保留备份：', backup)
        else:
            try:
                backup.unlink()
            except OSError:
                print('临时备份未能删除：', backup, file=sys.stderr)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument('--database', type=Path, default=Path(os.environ.get('EXAM_DATABASE', ROOT / 'database.db')))
    parser.add_argument('--csv', type=Path, default=ROOT / 'questions.csv')
    parser.add_argument('--dry-run', action='store_true', help='只读预览，不创建备份')
    parser.add_argument('--prune', action='store_true', help='允许删除旧题及清理无效关联')
    parser.add_argument('--map', action='append', default=[], metavar='OLD=NEW', help='确认同一道题，可重复指定')
    parser.add_argument('--drop', action='append', default=[], metavar='OLD', help='确认删除旧题身份，需 --prune')
    parser.add_argument('--keep-backup', action='store_true', help='成功后保留备份')
    try:
        run(parser.parse_args(argv))
    except (OSError, sqlite3.Error, ValueError, KeyError, TypeError) as exc:
        print('未完成更新：', exc, file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
