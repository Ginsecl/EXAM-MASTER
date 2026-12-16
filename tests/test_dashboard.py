import json
import os
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path
import sqlite3
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
with tempfile.TemporaryDirectory() as bootstrap:
    os.chdir(bootstrap)
    os.environ["EXAM_DATABASE"] = str(Path(bootstrap) / "database.db")
    os.environ["EXAM_SEED_CSV"] = ""
    import app as web
    import dashboard_data
    os.environ.pop("EXAM_DATABASE")
    os.environ.pop("EXAM_SEED_CSV")
    os.chdir(ROOT)


def utc_stamp(days_ago=0):
    return (datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(days=days_ago)).strftime('%Y-%m-%d %H:%M:%S')


class DashboardTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        os.chdir(self.temp.name)
        self.database = str(Path(self.temp.name) / 'database.db')
        web.app.config.update(TESTING=True, DATABASE=self.database, SEED_CSV=None, ALLOW_REGISTRATION=True)
        with web.app.app_context():
            web.init_db()
        self.client = web.app.test_client()
        self.register_and_login('learner')
        with self.client.session_transaction() as session:
            self.uid = session['user_id']
        with closing(sqlite3.connect(self.database)) as conn, conn:
            conn.executemany('INSERT INTO questions (id,stem,answer,qtype,category,difficulty,options) VALUES (?,?,?,?,?,?,?)', [
                ('1', '单选示例', 'A', '单选题', '基础', '简单', '{"A":"一","B":"二"}'),
                ('2', '多选示例', 'AB', '多选题', '基础', '中等', '{"A":"甲","B":"乙","C":"丙"}'),
                ('3', '文字填空', '北京', '填空题', '地理', '简单', '{}'),
                ('4', '判断示例', '正确', '判断题', '地理', '简单', '{}'),
            ])

    def tearDown(self):
        os.chdir(ROOT)
        self.temp.cleanup()

    def register_and_login(self, name):
        self.client.post('/register', data={'username': name, 'password': 'practice123',
                                            'confirm_password': 'practice123'})
        self.client.post('/login', data={'username': name, 'password': 'practice123'})
        with self.client.session_transaction() as session:
            return session['user_id']

    def context(self, uid=None):
        with web.app.app_context():
            return dashboard_data.dashboard_context(self.uid if uid is None else uid)

    def add_history(self, qid, correct, days_ago=0, answer='A'):
        with closing(sqlite3.connect(self.database)) as conn, conn:
            conn.execute('INSERT INTO history (user_id,question_id,user_answer,correct,timestamp) VALUES (?,?,?,?,?)',
                         (self.uid, qid, answer, 1 if correct else 0, utc_stamp(days_ago)))

    def add_progress(self, scope, qid):
        with closing(sqlite3.connect(self.database)) as conn, conn:
            conn.execute('INSERT OR REPLACE INTO sequential_progress (user_id,scope,question_id) VALUES (?,?,?)',
                         (self.uid, json.dumps(scope, sort_keys=True), qid))

    def test_empty_data_context(self):
        ctx = self.context()
        self.assertEqual(ctx['today_stats'], {'count': 0, 'correct': 0, 'accuracy': 0})
        self.assertEqual(len(ctx['week']), 7)
        self.assertTrue(all(day['count'] == 0 and day['accuracy'] is None for day in ctx['week']))
        self.assertTrue(ctx['week'][-1]['is_today'])
        self.assertEqual(ctx['week_total'], {'count': 0, 'correct': 0, 'accuracy': 0})
        self.assertEqual(ctx['trend']['points'], '')
        self.assertEqual(ctx['trend']['dots'], [])
        self.assertTrue(all(bar['h'] == 0 for bar in ctx['trend']['bars']))
        self.assertEqual(ctx['summary']['total'], 4)
        self.assertEqual(ctx['summary']['answered'], 0)
        self.assertEqual(ctx['summary']['wrong'], 0)
        # Equal totals fall back to name order (Unicode: 地 before 基).
        self.assertEqual([c['name'] for c in ctx['categories']], ['地理', '基础'])
        self.assertTrue(all(c['answered'] == 0 and c['accuracy'] == 0 and c['resume'] is None for c in ctx['categories']))
        self.assertEqual(ctx['resume']['total'], 4)
        self.assertEqual(ctx['resume']['position'], 0)
        self.assertFalse(ctx['resume']['has_progress'])
        self.assertEqual(ctx['difficulty_stats'], [])
        self.assertEqual(ctx['in_progress'], [])
        self.assertEqual(ctx['high_freq_wrong'], [])
        self.assertEqual(ctx['exam_stats'], {'count': 0, 'avg': 0, 'best': 0, 'recent': []})

    def test_week_counts_and_accuracy_exclude_old_history(self):
        self.add_history('1', True, days_ago=0)
        self.add_history('3', False, days_ago=0, answer='上海')
        self.add_history('2', True, days_ago=1)
        self.add_history('4', False, days_ago=3)
        self.add_history('1', True, days_ago=8)  # outside the seven day window
        ctx = self.context()
        self.assertEqual(ctx['today_stats'], {'count': 2, 'correct': 1, 'accuracy': 50})
        self.assertEqual(ctx['week_total'], {'count': 4, 'correct': 2, 'accuracy': 50})
        days = {day['date']: day for day in ctx['week']}
        today = ctx['week'][-1]
        self.assertEqual(days[today['date']]['count'], 2)
        self.assertEqual(days[(datetime.now() - timedelta(days=1)).date().isoformat()]['accuracy'], 100)
        self.assertEqual(days[(datetime.now() - timedelta(days=3)).date().isoformat()]['accuracy'], 0)
        self.assertEqual(days[(datetime.now() - timedelta(days=2)).date().isoformat()]['count'], 0)
        self.assertEqual(ctx['summary']['attempts'], 5)
        self.assertEqual(ctx['summary']['correct'], 3)
        self.assertEqual(ctx['summary']['accuracy'], 60)
        self.assertEqual(ctx['trend']['peak'], 2)
        self.assertEqual(len(ctx['trend']['dots']), 3)
        self.assertEqual(len(ctx['trend']['points'].split()), 3)
        today_bar = ctx['trend']['bars'][-1]
        self.assertEqual(today_bar['count'], 2)
        self.assertEqual(today_bar['h'], 140)  # full plot height for the peak day
        self.assertEqual(ctx['trend']['dots'][-1]['accuracy'], 50)
        self.assertEqual(ctx['trend']['dots'][-1]['y'], 88.0)

    def test_resume_position_and_category_progress(self):
        self.add_history('1', True, days_ago=0)
        self.add_history('2', True, days_ago=0)
        self.add_progress({'category': '基础'}, '2')
        ctx = self.context()
        base = next(c for c in ctx['categories'] if c['name'] == '基础')
        geo = next(c for c in ctx['categories'] if c['name'] == '地理')
        self.assertEqual(base['answered'], 2)
        self.assertEqual(base['attempts'], 2)
        self.assertEqual(base['accuracy'], 100)
        self.assertEqual(base['progress'], 100)
        self.assertEqual(base['resume'], {'position': 2, 'total': 2})
        self.assertEqual(geo['answered'], 0)
        self.assertIsNone(geo['resume'])
        self.assertEqual(ctx['resume']['scope'], {'category': '基础'})
        self.assertEqual(ctx['resume']['position'], 2)
        self.assertEqual(ctx['resume']['total'], 2)
        self.assertTrue(ctx['resume']['has_progress'])
        self.assertEqual(ctx['resume']['labels'], [{'key': 'category', 'label': '分类', 'value': '基础'}])

        # The latest scope wins for the resume card, the category card keeps its own position.
        self.add_progress({}, '3')
        ctx = self.context()
        self.assertEqual(ctx['resume']['scope'], {})
        self.assertEqual(ctx['resume']['position'], 3)
        self.assertEqual(ctx['resume']['total'], 4)
        self.assertEqual(ctx['resume']['labels'], [])
        base = next(c for c in ctx['categories'] if c['name'] == '基础')
        self.assertEqual(base['resume'], {'position': 2, 'total': 2})

    def test_legacy_resume_uses_current_question(self):
        with closing(sqlite3.connect(self.database)) as conn, conn:
            conn.execute('UPDATE users SET current_seq_qid=? WHERE id=?', ('4', self.uid))
        ctx = self.context()
        self.assertEqual(ctx['resume']['scope'], {})
        self.assertEqual(ctx['resume']['position'], 4)
        self.assertEqual(ctx['resume']['total'], 4)
        self.assertTrue(ctx['resume']['has_progress'])

    def test_high_frequency_wrong_questions_and_mastery(self):
        self.add_history('1', False, days_ago=2)
        self.add_history('1', False, days_ago=1)
        self.add_history('3', False, days_ago=1, answer='上海')
        self.add_history('1', True, days_ago=0)
        self.add_history('3', True, days_ago=0, answer='北京')
        self.add_history('3', True, days_ago=0, answer='北京')
        ctx = self.context()
        self.assertEqual([row['id'] for row in ctx['high_freq_wrong']], ['1'])
        top = ctx['high_freq_wrong'][0]
        self.assertEqual(top['mistakes'], 2)
        self.assertEqual(top['attempts'], 3)
        self.assertEqual(top['streak'], 1)
        self.assertTrue(top['last_time'])
        self.assertEqual(ctx['summary']['wrong'], 1)

    def test_in_progress_and_completed_exams(self):
        self.client.post('/start_exam', data={'question_count': '4'})
        ctx = self.context()
        self.assertEqual(len(ctx['in_progress']), 1)
        pending = ctx['in_progress'][0]
        self.assertEqual(pending['mode_label'], '模拟考试')
        self.assertEqual(pending['total'], 4)
        self.assertFalse(pending['expired'])
        self.assertEqual(ctx['exam_stats']['count'], 0)
        exam_id = pending['id']

        answers = {'answer_1': 'A', 'answer_2': ['B', 'A'], 'answer_3': '北京', 'answer_4': '正确'}
        self.client.post(f'/exam/{exam_id}', data=answers)
        ctx = self.context()
        self.assertEqual(ctx['in_progress'], [])
        stats = ctx['exam_stats']
        self.assertEqual(stats['count'], 1)
        self.assertEqual(stats['avg'], 100)
        self.assertEqual(stats['best'], 100)
        self.assertEqual(stats['recent'][0]['id'], exam_id)
        self.assertEqual(stats['recent'][0]['score'], 100.0)
        self.assertEqual(stats['recent'][0]['total'], 4)
        self.assertTrue(stats['recent'][0]['started'])

        # A second, lower score updates the average and keeps newest first.
        self.client.post('/start_exam', data={'question_count': '4'})
        second = self.context()['in_progress'][0]['id']
        self.client.post(f'/exam/{second}', data={'answer_1': 'B'})
        stats = self.context()['exam_stats']
        self.assertEqual(stats['count'], 2)
        self.assertEqual([row['id'] for row in stats['recent']], [second, exam_id])
        self.assertLess(stats['avg'], 100)
        self.assertEqual(stats['best'], 100)

    def test_timed_in_progress_exam_can_be_marked_expired(self):
        with closing(sqlite3.connect(self.database)) as conn, conn:
            conn.execute('INSERT INTO exam_sessions (user_id,mode,question_ids,start_time,duration,completed) '
                         'VALUES (?,?,?,?,?,0)',
                         (self.uid, 'timed', '["1","2"]',
                          (datetime.now() - timedelta(minutes=30)).isoformat(timespec='seconds'), 600))
        ctx = self.context()
        self.assertEqual(ctx['in_progress'][0]['mode_label'], '限时考试')
        self.assertTrue(ctx['in_progress'][0]['expired'])
        self.assertEqual(ctx['in_progress'][0]['total'], 2)

    def test_home_and_statistics_pages_render(self):
        self.add_history('1', False, days_ago=0)
        self.add_history('1', True, days_ago=0)
        self.add_history('1', True, days_ago=0)
        self.add_history('3', False, days_ago=1, answer='上海')
        self.add_progress({'category': '基础'}, '2')
        self.client.post('/start_exam', data={'question_count': '4'})
        exam_id = self.context()['in_progress'][0]['id']

        home = self.client.get('/')
        self.assertEqual(home.status_code, 200)
        body = home.get_data(as_text=True)
        for text in ('今日刷题', '按分类继续', '随机练习', '未完成考试', '待巩固错题', '接着上次的位置继续',
                     'dashboard.css', '第 2', '继续练习', '继续作答'):
            self.assertIn(text, body)
        self.assertIn('文字填空', body)  # still a wrong question
        self.assertNotIn('单选示例', body)  # mastered, must stay out of the wrong list

        answers = {'answer_1': 'A', 'answer_2': ['B', 'A'], 'answer_3': '北京', 'answer_4': '正确'}
        self.client.post(f'/exam/{exam_id}', data=answers)
        stats = self.client.get('/statistics')
        self.assertEqual(stats.status_code, 200)
        page = stats.get_data(as_text=True)
        for text in ('最近七天', '分类统计', '按难度回顾', '高频错题', '考试成绩', 'dashboard.css',
                     '答错 1 次', '共 8 题 · 正确率 75%', '模拟考试'):
            self.assertIn(text, page)
        self.assertIn('<polyline', page)
        self.assertIn('class="dash-bar', page)
        self.assertNotIn('还没有考试记录', page)

    def test_empty_pages_render_for_a_new_user(self):
        self.client.get('/logout')
        self.register_and_login('fresh')
        home = self.client.get('/')
        self.assertEqual(home.status_code, 200)
        body = home.get_data(as_text=True)
        for text in ('今天还没有作答', '还没有错题', '没有未完成的考试', '未开始'):
            self.assertIn(text, body)
        stats = self.client.get('/statistics')
        self.assertEqual(stats.status_code, 200)
        page = stats.get_data(as_text=True)
        for text in ('最近七天还没有练习记录', '还没有考试记录', '练习之后，这里会显示你的掌握情况'):
            self.assertIn(text, page)
        self.assertNotIn('<polyline', page)

    def test_home_does_not_leak_another_users_records(self):
        self.add_history('1', False, days_ago=0)
        self.client.get('/logout')
        other = self.register_and_login('other')
        ctx = self.context(other)
        self.assertEqual(ctx['summary']['attempts'], 0)
        self.assertEqual(ctx['today_stats']['count'], 0)
        self.assertEqual(ctx['high_freq_wrong'], [])

    def test_context_stays_extra_kwargs_for_app_index(self):
        # app.index passes the legacy kwargs explicitly, so the extra mapping must not repeat them.
        ctx = self.context()
        for key in ('stats', 'groups', 'recent', 'worst', 'resume_filters', 'today', 'types', 'letters'):
            self.assertNotIn(key, ctx)


if __name__ == '__main__':
    unittest.main()
