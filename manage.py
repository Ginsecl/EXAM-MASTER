#!/usr/bin/env python3
"""管理员账号管理工具（注册关闭时用来开号）。

用法：
    python manage.py add <用户名> <密码>     # 新建账号
    python manage.py list                    # 列出所有账号
    python manage.py passwd <用户名> <密码>   # 重置密码
    python manage.py del <用户名>            # 删除账号

示例：
    python manage.py add zhangsan 123456
"""
import sys

from werkzeug.security import generate_password_hash

import app as application
from db import get_db, query


def add(username, password):
    if not username or not password:
        print('用户名和密码不能为空。')
        return 1
    if len(password) < 6:
        print('密码至少 6 位。')
        return 1
    if query('SELECT 1 FROM users WHERE username=?', (username,), one=True):
        print(f'用户名 {username} 已存在。')
        return 1
    with get_db() as conn:
        conn.execute('INSERT INTO users (username, password_hash) VALUES (?, ?)',
                     (username, generate_password_hash(password)))
    print(f'已创建账号：{username}')
    return 0


def list_users():
    rows = query('SELECT id, username, created_at FROM users ORDER BY id')
    if not rows:
        print('（暂无账号）')
        return 0
    for r in rows:
        print(f"{r['id']:>3}  {r['username']:<20} {r['created_at']}")
    return 0


def passwd(username, password):
    if len(password) < 6:
        print('密码至少 6 位。')
        return 1
    with get_db() as conn:
        changed = conn.execute('UPDATE users SET password_hash=? WHERE username=?',
                               (generate_password_hash(password), username)).rowcount
    if not changed:
        print(f'没有找到用户 {username}。')
        return 1
    print(f'已重置 {username} 的密码。')
    return 0


def delete(username):
    with get_db() as conn:
        changed = conn.execute('DELETE FROM users WHERE username=?', (username,)).rowcount
        if changed:
            conn.execute('DELETE FROM history WHERE user_id NOT IN (SELECT id FROM users)')
            conn.execute('DELETE FROM favorites WHERE user_id NOT IN (SELECT id FROM users)')
            conn.execute('DELETE FROM comments WHERE user_id NOT IN (SELECT id FROM users)')
            conn.execute('DELETE FROM study_progress WHERE user_id NOT IN (SELECT id FROM users)')
    if not changed:
        print(f'没有找到用户 {username}。')
        return 1
    print(f'已删除账号 {username}（其答题记录一并清理）。')
    return 0


def main(argv):
    if len(argv) < 2:
        print(__doc__)
        return 1
    cmd = argv[1]
    try:
        if cmd == 'add' and len(argv) == 4:
            return add(argv[2], argv[3])
        if cmd == 'list':
            return list_users()
        if cmd == 'passwd' and len(argv) == 4:
            return passwd(argv[2], argv[3])
        if cmd == 'del' and len(argv) == 3:
            return delete(argv[2])
    except Exception as exc:  # noqa: BLE001
        print(f'出错：{exc}')
        return 1
    print(__doc__)
    return 1


if __name__ == '__main__':
    with application.app.app_context():
        sys.exit(main(sys.argv))
