#!/usr/bin/env python3
"""按 questions.csv 更新题库，并把用户记录里的题号重映射到新题号。

场景：questions.csv 里题号发生变化（如插入新题后后面题号整体后移）时，
直接 import_csv 会让 history / favorites / exam_sessions 里的旧题号指向
错误的题目。本脚本先按「题干」建立旧题号→新题号映射，改写这些记录，
再重建题库。

用法（服务器上，先激活虚拟环境）：
    cd ~/EXAM-MASTER
    source .venv/bin/activate
    python tools/update_questions.py
"""
import csv
import json
import os
import re
import shutil
import sys
from datetime import datetime

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import app as application  # noqa: E402
from db import get_db, import_csv, query  # noqa: E402


def norm(text):
    return re.sub(r"\s+", "", text or "")


def remap_question_ids(conn, mapping):
    """按行改写各表里的 question_id（不能按 WHERE question_id=旧值 逐条改，
    新旧题号区间重叠时会级联误改）。"""
    if not mapping:
        return

    # history：按主键逐行改
    for row in conn.execute("SELECT id, question_id FROM history").fetchall():
        new_id = mapping.get(str(row["question_id"]))
        if new_id:
            conn.execute("UPDATE history SET question_id=? WHERE id=?", (new_id, row["id"]))

    # favorites：按主键逐行改，若改后与已有记录冲突则删除该条
    seen = set()
    for row in conn.execute("SELECT id, user_id, question_id FROM favorites ORDER BY id").fetchall():
        new_id = mapping.get(str(row["question_id"]), str(row["question_id"]))
        key = (row["user_id"], new_id)
        if key in seen:
            conn.execute("DELETE FROM favorites WHERE id=?", (row["id"],))
            continue
        seen.add(key)
        if new_id != str(row["question_id"]):
            conn.execute("UPDATE favorites SET question_id=? WHERE id=?", (new_id, row["id"]))

    # sequential_progress：主键 (user_id, scope)
    for row in conn.execute("SELECT rowid, question_id FROM sequential_progress").fetchall():
        new_id = mapping.get(str(row["question_id"]))
        if new_id:
            conn.execute("UPDATE sequential_progress SET question_id=? WHERE rowid=?", (new_id, row["rowid"]))

    # users.current_seq_qid
    for row in conn.execute("SELECT id, current_seq_qid FROM users WHERE current_seq_qid IS NOT NULL").fetchall():
        new_id = mapping.get(str(row["current_seq_qid"]))
        if new_id:
            conn.execute("UPDATE users SET current_seq_qid=? WHERE id=?", (new_id, row["id"]))

    # exam_sessions：question_ids 与 paper 快照里的 id
    for sess in conn.execute("SELECT id, question_ids, paper FROM exam_sessions").fetchall():
        ids = json.loads(sess["question_ids"] or "[]")
        new_ids = [mapping.get(str(i), str(i)) for i in ids]
        paper = json.loads(sess["paper"] or "[]")
        for item in paper:
            key = str(item.get("id"))
            if key in mapping:
                item["id"] = mapping[key]
        conn.execute("UPDATE exam_sessions SET question_ids=?, paper=? WHERE id=?",
                     (json.dumps(new_ids), json.dumps(paper, ensure_ascii=False), sess["id"]))


def main():
    db_path = application.app.config["DATABASE"]
    backup = f"{db_path}.bak.{datetime.now():%Y%m%d%H%M%S}"
    shutil.copy2(db_path, backup)
    print("已备份数据库 ->", backup)

    with application.app.app_context():
        old = query("SELECT id, stem FROM questions")
        rows = list(csv.DictReader(open(os.path.join(ROOT, "questions.csv"),
                                        encoding="utf-8-sig", newline="")))
        new_by_stem = {}
        for r in rows:
            new_by_stem.setdefault(norm(r["题干"]), str(r["题号"]))

        mapping, missing = {}, []
        for row in old:
            nid = new_by_stem.get(norm(row["stem"]))
            if nid is None:
                missing.append(str(row["id"]))
            elif nid != str(row["id"]):
                mapping[str(row["id"])] = nid

        print(f"旧题 {len(old)} 道；题号需要调整 {len(mapping)} 道；新库中找不到的旧题 {len(missing)} 道")
        if missing:
            print("  注意：以下旧题在新 CSV 中不存在，其历史记录将保留原题号：", ", ".join(missing[:20]))

        conn = get_db()
        remap_question_ids(conn, mapping)
        conn.commit()
        print("已重映射历史记录/收藏/考试记录中的题号")

        conn.execute("DELETE FROM questions")
        conn.commit()
        added, updated = import_csv(open(os.path.join(ROOT, "questions.csv"),
                                         encoding="utf-8-sig").read())
        total = query("SELECT COUNT(*) AS n FROM questions", one=True)["n"]
        print(f"题库已更新：新增 {added} 题，更新 {updated} 题，当前共 {total} 题")
        for row in query("SELECT category, COUNT(*) AS n FROM questions GROUP BY category"):
            print(f"  {row['category']}: {row['n']} 题")
        print("完成。记得重启服务：sudo systemctl restart exam")


if __name__ == "__main__":
    main()