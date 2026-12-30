import csv
import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from flask import Flask

import db
from tools import update_questions as updater


class UpdateTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.path = self.root / 'bank.db'
        self.source = self.root / 'questions.csv'
        app = Flask(__name__)
        app.config.update(DATABASE=str(self.path), SEED_CSV=None)
        app.teardown_appcontext(db.close_db)
        with app.app_context():
            db.init_db()
        self.conn = sqlite3.connect(self.path)
        self.addCleanup(self.conn.close)
        self.conn.executescript('''
            INSERT INTO users(id,username,password_hash,current_seq_qid) VALUES(1,'learner','unused','1');
            INSERT INTO history(user_id,question_id,user_answer,correct) VALUES(1,'1','B',0),(1,'2','A',1);
            INSERT INTO favorites(user_id,question_id,tag) VALUES(1,'1','first'),(1,'2','second');
            INSERT INTO sequential_progress VALUES(1,'{}','2');
        ''')
        self.original = [('1', '甲'), ('2', '乙')]
        self.write(self.original)
        with app.app_context():
            db.import_csv(self.source.read_text(encoding='utf-8-sig'))
        self.conn.execute("UPDATE questions SET created_at='original'")
        self.conn.commit()

    def write(self, pairs):
        with self.source.open('w', encoding='utf-8-sig', newline='') as file:
            writer = csv.DictWriter(file, fieldnames=db.CSV_FIELDS)
            writer.writeheader()
            for key, stem in pairs:
                writer.writerow({'题号': key, '题干': stem, '题型': '单选题', 'A': 'x', 'B': 'y', '答案': 'A'})

    def update(self, *args):
        return updater.main(['--database', str(self.path), '--csv', str(self.source), *args])

    def data(self, sql):
        return self.conn.execute(sql).fetchall()

    def test_swap_and_dry_run(self):
        with self.conn:
            self.conn.execute("INSERT INTO comments(user_id,question_id,body) VALUES(1,'1','甲的解析')")
            self.conn.execute("INSERT INTO study_progress VALUES(1,'{}','2')")
        self.write([('2', '甲'), ('1', '乙')])
        before = self.path.read_bytes()
        self.assertEqual(self.update('--dry-run'), 0)
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual(self.update(), 0)
        self.assertEqual(self.data('SELECT question_id,tag FROM favorites ORDER BY id'), [('2','first'), ('1','second')])
        self.assertEqual(self.data('SELECT question_id FROM history ORDER BY id'), [('2',), ('1',)])
        self.assertEqual(self.data('SELECT current_seq_qid FROM users'), [('2',)])
        self.assertEqual(self.data('SELECT question_id FROM sequential_progress'), [('1',)])
        self.assertEqual(self.data('SELECT question_id FROM comments'), [('2',)])
        self.assertEqual(self.data('SELECT question_id FROM study_progress'), [('1',)])
        self.assertEqual(self.data('SELECT DISTINCT created_at FROM questions'), [('original',)])
        self.assertFalse(list(self.root.glob('*.bak*')))

    def test_bad_csv_no_writes(self):
        for pairs in [[], [('1','甲'), ('1','乙')], [('1','')]]:
            self.write(pairs)
            before = self.path.read_bytes()
            self.assertNotEqual(self.update('--prune'), 0)
            self.assertEqual(before, self.path.read_bytes())

    def test_collision_prune_only_deletes_original_owner(self):
        self.write([('1','乙')])
        self.assertNotEqual(self.update(), 0)
        self.assertEqual(self.update('--prune'), 0)
        self.assertEqual(self.data('SELECT question_id,tag FROM favorites'), [('1','second')])
        self.assertEqual(self.data('SELECT question_id,correct FROM history'), [('1',1)])
        self.assertEqual(self.data('SELECT current_seq_qid FROM users'), [(None,)])

    def test_rollback_and_backup(self):
        self.write([('2','甲'), ('1','乙'), ('3','新题')])
        self.conn.execute("CREATE TRIGGER fail BEFORE INSERT ON questions WHEN NEW.id='3' BEGIN SELECT RAISE(ABORT,'abort test'); END")
        before = list(self.conn.iterdump())
        self.assertNotEqual(self.update(), 0)
        self.assertEqual(list(self.conn.iterdump()), before)
        with closing(sqlite3.connect(next(self.root.glob('*.bak*')))) as backup:
            self.assertEqual(list(backup.iterdump()), before)

    def test_format_and_strings(self):
        self.assertEqual(updater.norm('if(x){ String a="a b"; }'), updater.norm('```java\nif(x) {\n    String a="a b";\n}\n```'))
        self.assertNotEqual(updater.norm('"a b"'), updater.norm('"ab"'))
        self.assertEqual(updater.norm('若int a = 7;则'), updater.norm('若\n```java\nint a = 7;\n```\n则'))
        self.assertNotEqual(updater.norm('int a'), updater.norm('inta'))
        self.write([('1','`甲`'), ('2','乙')])
        self.assertEqual(self.update(), 0)
        self.assertEqual(self.data("SELECT stem FROM questions WHERE id='1'"), [('`甲`',)])

    def test_no_guessing(self):
        self.write([('1','另一道题'), ('2','乙')])
        self.assertNotEqual(self.update('--prune'), 0)
        self.assertNotEqual(self.update('--map','1=1','--map','2=1'), 0)
        self.assertEqual(self.update('--map','1=1'), 0)

    def test_exam_snapshot(self):
        paper = json.dumps([{'id':'1','stem':'甲'}])
        self.conn.execute("INSERT INTO exam_sessions(user_id,mode,question_ids,start_time,duration,paper) "
                          "VALUES(1,'exam',?,'now',0,?)", ('["1"]', paper))
        self.conn.commit()
        self.conn.execute("UPDATE questions SET explanation='旧解析' WHERE id='1'")
        self.conn.commit()
        self.assertEqual(self.update(), 0)  # 解析不影响答题与评分
        self.write([('2','甲'), ('1','乙')])
        self.assertNotEqual(self.update(), 0)
        self.conn.execute('UPDATE exam_sessions SET completed=1')
        self.conn.commit()
        self.assertEqual(self.update(), 0)
        self.assertEqual(self.data('SELECT paper FROM exam_sessions'), [(paper,)])

    def test_reuse_orphan_and_explicit_drop(self):
        self.conn.execute("INSERT INTO history(user_id,question_id,user_answer,correct) VALUES(1,'3','B',0)")
        self.conn.commit()
        self.write([('1','新题'), ('2','乙'), ('3','丙')])
        self.assertNotEqual(self.update(), 0)
        self.assertEqual(self.update('--prune', '--drop', '1'), 0)
        self.assertEqual(self.data('SELECT question_id FROM history'), [('2',)])
        self.assertEqual(self.data('SELECT question_id FROM favorites'), [('2',)])
        self.assertNotEqual(self.update('--prune', '--drop', '1'), 0)

    def test_duplicate_stems_need_unique_options_or_confirmation(self):
        self.write([('3','甲'), ('4','甲'), ('2','乙')])
        self.assertNotEqual(self.update('--prune'), 0)
        self.assertEqual(self.update('--map', '1=4'), 0)
        self.assertEqual(self.data('SELECT question_id FROM history ORDER BY id'), [('4',), ('2',)])

    def test_backup_timestamp_and_collision(self):
        from unittest.mock import patch

        path = self.root.resolve() / 'snapshot.db'
        with closing(sqlite3.connect(path)) as conn:
            conn.execute('CREATE TABLE sample (id INTEGER)')
        with patch('time.time', return_value=1700000000):
            backups = [updater.backup_database(path) for _ in range(3)]
        self.assertRegex(backups[0].name, r'^snapshot\.db\.bak\.\d{8}_\d{6}$')
        self.assertEqual([b.name for b in backups], [backups[0].name + s for s in ('', '_1', '_2')])

    def test_wal_snapshot_and_idempotence(self):
        self.conn.execute('PRAGMA journal_mode=WAL')
        self.conn.execute("UPDATE favorites SET tag='recent' WHERE question_id='2'")
        self.conn.commit()
        self.write([*self.original, ('3', '丙')])
        self.assertEqual(self.update('--keep-backup'), 0)
        with closing(sqlite3.connect(next(self.root.glob('*.bak*')))) as backup:
            self.assertEqual(backup.execute("SELECT tag FROM favorites WHERE question_id='2'").fetchone(), ('recent',))
            self.assertEqual(backup.execute('SELECT COUNT(*) FROM questions').fetchone(), (2,))
        self.assertEqual(self.update('--keep-backup'), 0)
        self.assertEqual(len(list(self.root.glob('*.bak*'))), 1)
