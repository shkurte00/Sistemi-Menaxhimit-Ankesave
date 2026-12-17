import os
import unittest
from datetime import datetime

os.environ.setdefault('SECRET_KEY', 'test-secret-key')
os.environ.setdefault('MYSQL_PASSWORD', '')

import app as app_module


class AppRoutesTest(unittest.TestCase):
    def setUp(self):
        app_module.app.config['TESTING'] = True
        self.client = app_module.app.test_client()

    def test_login_page_is_public(self):
        response = self.client.get('/login')
        self.assertEqual(response.status_code, 200)

    def test_forgot_password_page_is_public(self):
        response = self.client.get('/forgot-password')
        self.assertEqual(response.status_code, 200)

    def test_complaints_api_requires_login(self):
        response = self.client.get('/api/complaints')
        self.assertEqual(response.status_code, 401)

    def test_admin_page_requires_admin_role(self):
        response = self.client.get('/admin')
        self.assertEqual(response.status_code, 302)

    def test_security_cookies_are_http_only_and_samesite_lax(self):
        self.assertTrue(app_module.app.config['SESSION_COOKIE_HTTPONLY'])
        self.assertEqual(app_module.app.config['SESSION_COOKIE_SAMESITE'], 'Lax')

    def test_attachment_api_requires_login(self):
        response = self.client.get('/api/complaints/1/attachments')
        self.assertEqual(response.status_code, 401)

    def test_assignment_api_requires_admin_role(self):
        response = self.client.post(
            '/api/complaints/1/assignment',
            json={'assigned_admin_id': 1, 'due_at': '2026-12-01T12:00'}
        )
        self.assertEqual(response.status_code, 403)

    def test_separate_complaint_form_requires_login(self):
        response = self.client.get('/complaints/new')
        self.assertEqual(response.status_code, 302)

    def test_oauth_route_requires_configuration(self):
        response = self.client.get('/oauth/google')
        self.assertEqual(response.status_code, 503)

    def test_auth_pages_show_all_optional_oauth_options(self):
        for route in ('/login', '/register'):
            response = self.client.get(route)
            self.assertEqual(response.status_code, 200)
            self.assertIn(b'Google / Gmail', response.data)
            self.assertIn(b'Facebook', response.data)
            self.assertIn(b'GitHub', response.data)
            self.assertIn('Nuk është konfiguruar', response.get_data(as_text=True))

    def test_pdf_export_requires_admin_role(self):
        response = self.client.get('/admin/export/pdf')
        self.assertEqual(response.status_code, 302)

    def test_system_pdf_can_be_generated(self):
        pdf = app_module.build_system_pdf(
            {'total': 1, 'pending': 1, 'reviewing': 0, 'resolved': 0, 'rejected': 0},
            [{
                'id': 1,
                'full_name': 'Klient Test',
                'email': 'klient@example.com',
                'role': 'client',
                'created_at': datetime(2026, 1, 1)
            }],
            [{'id': 1, 'name': 'Tjetër', 'description': 'Kategori test'}],
            [{
                'id': 1,
                'full_name': 'Klient Test',
                'title': 'Ankesë test',
                'category_name': 'Tjetër',
                'complaint_type': 'Online',
                'priority': 'Mesatare',
                'status': 'Në pritje',
                'created_at': datetime(2026, 1, 1),
                'due_at': datetime(2026, 1, 2),
                'assigned_admin_name': 'Admin Test',
                'description': 'Përshkrim testi',
                'admin_response': ''
            }],
            [],
            [],
            []
        )
        self.assertTrue(pdf.read().startswith(b'%PDF'))

    def test_notifications_api_requires_login(self):
        response = self.client.get('/api/notifications')
        self.assertEqual(response.status_code, 401)

    def test_audit_log_requires_admin_role(self):
        response = self.client.get('/admin/audit-log')
        self.assertEqual(response.status_code, 302)

    def test_csv_export_requires_admin_role(self):
        response = self.client.get('/admin/export/csv')
        self.assertEqual(response.status_code, 302)

    def test_profile_requires_login(self):
        response = self.client.get('/profile')
        self.assertEqual(response.status_code, 302)

    def test_public_tracking_page_is_available(self):
        response = self.client.get('/track')
        self.assertEqual(response.status_code, 200)

    def test_rating_api_requires_login(self):
        response = self.client.get('/api/complaints/1/rating')
        self.assertEqual(response.status_code, 401)


if __name__ == '__main__':
    unittest.main()
