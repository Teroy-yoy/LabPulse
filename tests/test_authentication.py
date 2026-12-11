import os
import sqlite3
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("LABPULSE_SECRET_KEY", "test-only-key")
import app as labpulse
from database_manager import migrate_database
from user_admin import create_user, set_user_active, set_user_role
from tests.test_support import login_client


class AuthenticationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.database = Path(self.tmp.name) / "auth.sqlite"
        self.original_database = labpulse.DATABASE
        self.addCleanup(self.restore_database)
        labpulse.DATABASE = self.database
        migrate_database(self.database)
        create_user(self.database, "administrator", "admin", "temporary-test-password-123")
        create_user(self.database, "technician", "technician", "temporary-test-password-123")
        create_user(self.database, "observer", "viewer", "temporary-test-password-123")

    def restore_database(self):
        labpulse.DATABASE = self.original_database

    def client_for(self, username, password="temporary-test-password-123"):
        client = labpulse.app.test_client()
        with client.session_transaction() as session:
            session["csrf_token"] = "auth-test-csrf-token"
        response = client.post("/login", data={
            "username": username,
            "password": password,
            "csrf_token": "auth-test-csrf-token",
        })
        return client, response

    def post(self, client, path, **data):
        with client.session_transaction() as session:
            token = session.setdefault("csrf_token", "auth-test-csrf-token")
        return client.post(path, data={**data, "csrf_token": token})

    def test_unauthenticated_pages_redirect_to_login(self):
        response = labpulse.app.test_client().get("/equipment")
        self.assertEqual(response.status_code, 302)
        self.assertIn("/login", response.location)

    def test_invalid_credentials_are_rejected_without_echoing_password(self):
        client, response = self.client_for("administrator", "wrong-password")
        self.assertEqual(response.status_code, 401)
        self.assertIn(b"Invalid username or password", response.data)
        self.assertNotIn(b"wrong-password", response.data)

    def test_login_post_requires_csrf_token(self):
        response = labpulse.app.test_client().post("/login", data={
            "username": "administrator", "password": "temporary-test-password-123"
        })
        self.assertEqual(response.status_code, 400)

    def test_password_is_hashed_and_login_works_case_insensitively(self):
        client, response = self.client_for("ADMINISTRATOR")
        self.assertEqual(response.status_code, 302)
        self.assertEqual(client.get("/equipment").status_code, 200)
        db = sqlite3.connect(self.database)
        try:
            stored = db.execute("SELECT password_hash FROM users WHERE username='administrator'").fetchone()[0]
        finally:
            db.close()
        self.assertNotEqual(stored, "temporary-test-password-123")

    def test_viewer_is_read_only_even_when_posting_directly(self):
        client, response = self.client_for("observer")
        self.assertEqual(response.status_code, 302)
        self.assertEqual(client.get("/equipment").status_code, 200)
        denied = self.post(client, "/equipment/add", asset_code="A-1", name="Asset", room="Lab")
        self.assertEqual(denied.status_code, 403)
        denied_issue = self.post(client, "/issues/report", equipment_id="1", description="Issue")
        self.assertEqual(denied_issue.status_code, 403)

    def test_technician_can_report_issues_but_cannot_manage_equipment(self):
        client, response = self.client_for("technician")
        self.assertEqual(response.status_code, 302)
        equipment = self.post(client, "/equipment/add", asset_code="A-1", name="Asset", room="Lab")
        self.assertEqual(equipment.status_code, 403)
        db = sqlite3.connect(self.database)
        try:
            db.execute("INSERT INTO equipment(asset_code,name,room) VALUES ('A-1','Asset','Lab')")
            db.commit()
        finally:
            db.close()
        issue = self.post(client, "/issues/report", equipment_id="1", description="Loose cable")
        self.assertEqual(issue.status_code, 302)

    def test_admin_can_manage_equipment_and_logout(self):
        client, response = self.client_for("administrator")
        self.assertEqual(response.status_code, 302)
        created = self.post(client, "/equipment/add", asset_code="A-2", name="Asset", room="Lab")
        self.assertEqual(created.status_code, 302)
        logout = self.post(client, "/logout")
        self.assertEqual(logout.status_code, 302)
        self.assertEqual(client.get("/equipment").status_code, 302)

    def test_cli_role_management_preserves_last_active_admin(self):
        set_user_role(self.database, "observer", "technician")
        client, response = self.client_for("observer")
        self.assertEqual(response.status_code, 302)
        self.assertEqual(self.post(client, "/issues/report", equipment_id="1", description="Issue").status_code, 302)
        with self.assertRaisesRegex(ValueError, "last active administrator"):
            set_user_active(self.database, "administrator", False)
        with self.assertRaisesRegex(ValueError, "last active administrator"):
            set_user_role(self.database, "administrator", "viewer")

    def test_session_cookie_defaults_are_hardened_for_local_and_https_modes(self):
        self.assertTrue(labpulse.app.config["SESSION_COOKIE_HTTPONLY"])
        self.assertEqual(labpulse.app.config["SESSION_COOKIE_SAMESITE"], "Lax")

    def test_security_headers_are_set(self):
        response = labpulse.app.test_client().get("/login")
        self.assertEqual(response.headers["X-Content-Type-Options"], "nosniff")
        self.assertEqual(response.headers["X-Frame-Options"], "DENY")
        self.assertEqual(response.headers["Referrer-Policy"], "strict-origin-when-cross-origin")

    def test_request_body_limit_is_configured(self):
        self.assertEqual(labpulse.app.config["MAX_CONTENT_LENGTH"], 64 * 1024)
        response = labpulse.app.test_client().post(
            "/login", data={"username": "x" * (64 * 1024), "password": "x"}
        )
        self.assertEqual(response.status_code, 413)

    def test_equipment_text_fields_are_length_limited(self):
        client, login_response = self.client_for("administrator")
        self.assertEqual(login_response.status_code, 302)
        response = self.post(
            client, "/equipment/add", asset_code="A-1", name="N" * 121,
            room="Lab", category=""
        )
        self.assertEqual(response.status_code, 302)
        db = sqlite3.connect(self.database)
        try:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM equipment").fetchone()[0], 0)
        finally:
            db.close()


if __name__ == "__main__":
    unittest.main()
