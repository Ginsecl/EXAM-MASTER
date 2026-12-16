#!/usr/bin/env python3
"""按 questions.csv 更新题库，并把用户记录里的题号重映射到新题号。

题号发生变化（插入/删除/重排）时，直接 import_csv 会让 history /
favorites / exam_sessions 里的旧题号指向错误的题目。本脚本先建立
「旧题号 → 新题号」映射，改写这些记录，再重建题库。

匹配策略（依次尝试）：
  1. 题干完全相同 → 同一道题，按新题号重映射
  2. 题干不完全相同 → 用相似度找最接近的题（容忍改题干、改题号同时发生）
  3. 找不到足够相似的 → 视为该题已删除，其记录在 --prune 时清理

用法（服务器上，先激活虚拟环境）：
    cd ~/EXAM-MASTER
    source .venv/bin/activate
    python tools/update_questions.py            # 只更新题库 + 重映射题号
    python tools/update_questions.py --prune    # 额外清理已删除题目的记录
"""
import csv
import json
import os
import re
import shutil
import sys
from datetime import datetime
from difflib import SequenceMatcher

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import app as application  # noqa: E402
from db import get_db, import_csv, query  # noqa: E402

SIMILARITY = 0.6  # 题干相似度阈值，低于此值认为不是同一道题


def norm(text):
    return re.sub(r"\s+", "", text or "")


def similar(a, b):
    return SequenceMatcher(None, a, b).ratio()


def build_mapping(old_rows, new_rows):
    """返回 (mapping, edited, deleted)。

    mapping: 旧题号 -> 新题号（题号变了但题目还在）
    edited:  题干改了、题号没变（记录保留原题号）
    deleted: 在新 CSV 中已找不到的旧题号
    """
    new_by_stem = {}
    for r in new_rows:
        new_by_stem.setdefault(norm(r["题干"]), str(r["题号"]))
    new_by_id = {str(r["题号"]): norm(r["题干"]) for r in new_rows}

    mapping, edited, deleted = {}, [], []
    claimed = set()          # 已被认领的新题号
    pending = []             # 题干精确匹配失败的旧题

    for row in old_rows:
        old_id = str(row["id"])
        nid = new_by_stem.get(norm(row["stem"]))
        if nid is not None and nid not in claimed:
            claimed.add(nid)
            if nid != old_id:
                mapping[old_id] = nid
            continue
        pending.append(row)

    # 相似度兜底：容忍「改题干」「改题干+改题号」两种情况
    unclaimed = [rid for rid in new_by_id if rid not in claimed]
    for row in pending:
        old_id = str(row["id"])
        old_stem = norm(row["stem"])
        # 优先与同题号比较（改题干但题号未变）
        candidates = []
        if old_id in new_by_id and old_id not in claimed:
            candidates.append(old_id)
        candidates += [rid for rid in unclaimed if rid != old_id]

        best_id, best_score = None, 0.0
        for rid in candidates:
            score = similar(old_stem, new_by_id[rid])
            if score > best_score:
                best_id, best_score = rid, score
        if best_id and best_score >= SIMILARITY:
            claimed.add(best_id)
            if best_id != old_id:
                mapping[old_id] = best_id
            else:
                edited.append(old_id)
        else:
            deleted.append(old_id)
    return mapping, edited, deleted


def remap_question_ids(conn, mapping):
    """按行改写各表里的 question_id（不能按 WHERE question_id=旧值 逐条改，
    新旧题号区间重叠时会级联误改）。"""
    if not mapping:
        return
    for row in conn.execute("SELECT id, question_id FROM history").fetchall():
        new_id = mapping.get(str(row["question_id"]))
        if new_id:
            conn.execute("UPDATE history SET question_id=? WHERE id=?", (new_id, row["id"]))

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

    for row in conn.execute("SELECT rowid, question_id FROM sequential_progress").fetchall():
        new_id = mapping.get(str(row["question_id"]))
        if new_id:
            conn.execute("UPDATE sequential_progress SET question_id=? WHERE rowid=?", (new_id, row["rowid"]))

    for row in conn.execute("SELECT id, current_seq_qid FROM users WHERE current_seq_qid IS NOT NULL").fetchall():
        new_id = mapping.get(str(row["current_seq_qid"]))
        if new_id:
            conn.execute("UPDATE users SET current_seq_qid=? WHERE id=?", (new_id, row["id"]))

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


def prune_records(conn, deleted, edited):
    """清理已删除题目的记录。

    必须在重建 questions 表之前调用：被删题目的题号可能被别的题占用，
    重建后就查不出「已删除」了。
    """
    valid = set()
    if deleted:
        marks = ",".join("?" * len(deleted))
        counts = {}
        for table in ("history", "favorites", "sequential_progress"):
            counts[table] = conn.execute(
                f"DELETE FROM {table} WHERE question_id IN ({marks})", deleted).rowcount
        conn.execute(f"UPDATE users SET current_seq_qid=NULL WHERE current_seq_qid IN ({marks})", deleted)
        return counts
    return {"history": 0, "favorites": 0, "sequential_progress": 0}


def prune_legacy_orphans(conn, keep):
    """清理指向不存在题目的历史遗留记录（不受 keep 白名单保护）。"""
    valid = {str(row["id"]) for row in conn.execute("SELECT id FROM questions")} | set(keep)
    counts = {}
    for table in ("history", "favorites", "sequential_progress"):
        deleted = 0
        for row in conn.execute(f"SELECT rowid AS rid, question_id FROM {table}").fetchall():
            if str(row["question_id"]) not in valid:
                conn.execute(f"DELETE FROM {table} WHERE rowid=?", (row["rid"],))
                deleted += 1
        counts[table] = deleted
    return counts


def main():
    prune = "--prune" in sys.argv
    db_path = application.app.config["DATABASE"]
    backup = f"{db_path}.bak.{datetime.now():%Y%m%d%H%M%S}"
    shutil.copy2(db_path, backup)
    print("已备份数据库 ->", backup)

    with application.app.app_context():
        old = query("SELECT id, stem FROM questions")
        new_rows = list(csv.DictReader(open(os.path.join(ROOT, "questions.csv"),
                                            encoding="utf-8-sig", newline="")))
        mapping, edited, deleted = build_mapping(old, new_rows)

        print(f"旧题 {len(old)} 道；题号重映射 {len(mapping)} 道；"
              f"承接改题干 {len(edited)} 道；判定删除 {len(deleted)} 道")
        if mapping:
            print("  重映射示例:", ", ".join(f"{k}→{v}" for k, v in list(mapping.items())[:5]))
        if edited:
            print("  改题干（题号不变）:", ", ".join(edited[:10]))
        if deleted:
            print("  已删除:", ", ".join(deleted[:20]))

        conn = get_db()
        if prune and deleted:
            counts = prune_records(conn, deleted, edited)
            print(f"已清理已删除题目的记录：history {counts['history']} 条，"
                  f"favorites {counts['favorites']} 条，sequential_progress {counts['sequential_progress']} 条")

        remap_question_ids(conn, mapping)
        conn.commit()

        conn.execute("DELETE FROM questions")
        conn.commit()
        added, updated = import_csv(open(os.path.join(ROOT, "questions.csv"),
                                         encoding="utf-8-sig").read())
        total = query("SELECT COUNT(*) AS n FROM questions", one=True)["n"]
        print(f"题库已更新：新增 {added} 题，更新 {updated} 题，当前共 {total} 题")

        if prune:
            legacy = prune_legacy_orphans(conn, keep=edited)
            conn.commit()
            if any(legacy.values()):
                print(f"另清理历史遗留孤儿记录：{legacy}")
        elif deleted:
            print("提示：如需清除已删除题目的历史/收藏记录，重跑并加 --prune")

        for row in query("SELECT category, COUNT(*) AS n FROM questions GROUP BY category"):
            print(f"  {row['category']}: {row['n']} 题")
        print("完成。记得重启服务：sudo systemctl restart exam")


if __name__ == "__main__":
    main()