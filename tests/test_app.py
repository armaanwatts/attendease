"""Offline regression tests for AttendEase. No Neon connection required."""
import unittest
from unittest.mock import patch

import app as attend


class FakeResult:
    def __init__(self, one=None):
        self.one = one
    def fetchone(self):
        return self.one


class FakeConn:
    def __init__(self, session, student, record):
        self.session, self.student, self.record = session, student, record
        self.calls = []
    def __enter__(self):
        return self
    def __exit__(self, *args):
        pass
    def execute(self, sql, args=()):
        self.calls.append((sql, args))
        if 'FROM sessions WHERE token=' in sql:
            return FakeResult(self.session)
        if 'FROM student_records sr JOIN class_students' in sql:
            return FakeResult(self.student)
        if 'INSERT INTO attendance_v2' in sql:
            return FakeResult(self.record)
        if 'SELECT status FROM attendance_v2' in sql:
            return FakeResult({'status': 'absent'})
        raise AssertionError('Unexpected query: '+sql)


class ApiTests(unittest.TestCase):
    def setUp(self):
        self.client = attend.app.test_client()

    def test_health_does_not_need_database(self):
        with patch.object(attend, 'ensure_initialized', side_effect=AssertionError('DB called')):
            response = self.client.get('/api/health')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json['status'], 'ok')

    def test_invalid_integer_rejected(self):
        with self.assertRaises(attend.APIError):
            attend.integer_field({'minutes': 'oops'}, 'minutes')
        self.assertEqual(attend.integer_field({'minutes': '8'}, 'minutes'), 8)

    def test_qr_checkin_rejects_expired_session(self):
        db = FakeConn({'id': 5, 'class_id': 2, 'closed': 1, 'expires_ts': 9999999999},
                      None, None)
        with patch.object(attend, 'conn', return_value=db):
            with patch.object(attend, 'ensure_initialized'):
                response = self.client.post('/api/qr-checkin', json={'token':'t','student_id':'S001'})
        self.assertEqual(response.status_code, 410)
        self.assertEqual(len(db.calls), 1)

    def test_qr_checkin_does_not_override_manual_absence(self):
        db = FakeConn({'id': 5, 'class_id': 2, 'closed': 0, 'expires_ts': 9999999999},
                      {'id': 9}, None)
        with patch.object(attend, 'conn', return_value=db):
            with patch.object(attend, 'ensure_initialized'):
                response = self.client.post('/api/qr-checkin', json={'token':'t','student_id':'S001'})
        self.assertEqual(response.status_code, 409)
        self.assertIn('teacher', response.json['error'].lower())

    def test_qr_checkin_accepts_first_valid_scan(self):
        db = FakeConn({'id': 5, 'class_id': 2, 'closed': 0, 'expires_ts': 9999999999},
                      {'id': 9}, {'student_id': 9})
        with patch.object(attend, 'conn', return_value=db):
            with patch.object(attend, 'ensure_initialized'):
                response = self.client.post('/api/qr-checkin', json={'token':'t','student_id':'S001'})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json['status'], 'present')
        self.assertFalse(response.json['already'])


if __name__ == '__main__':
    unittest.main()
