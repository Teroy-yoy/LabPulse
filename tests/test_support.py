"""Shared isolated-account helpers for Flask route tests."""

from database_manager import migrate_database
from user_admin import create_user


def prepare_user(database, role="admin", username="test-admin"):
    migrate_database(database)
    create_user(database, username, role, "temporary-test-password-123")


def login_client(client, username="test-admin"):
    with client.session_transaction() as session:
        session["csrf_token"] = "test-login-csrf-token"
    return client.post("/login", data={
        "username": username,
        "password": "temporary-test-password-123",
        "csrf_token": "test-login-csrf-token",
    })
