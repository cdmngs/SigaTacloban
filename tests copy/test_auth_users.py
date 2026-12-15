from __future__ import annotations

from app.main import app
from tests.conftest import login


CSRF = {"X-Requested-With": "SigaTacloban"}


def test_wrong_password_has_generic_error(seeded_client):
    response = seeded_client.post(
        "/auth/login",
        json={"email": "admin@bfp.gov.ph", "password": "wrong-password"},
        headers=CSRF,
    )
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "INVALID_CREDENTIALS"


def test_random_six_character_password_fails(seeded_client):
    response = seeded_client.post(
        "/auth/login",
        json={"email": "admin@bfp.gov.ph", "password": "Ab!7xQ"},
        headers=CSRF,
    )
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "INVALID_CREDENTIALS"


def test_unknown_email_has_same_error_as_wrong_password(seeded_client):
    response = seeded_client.post(
        "/auth/login",
        json={"email": "unknown@bfp.gov.ph", "password": "ValidPass123!"},
        headers=CSRF,
    )
    assert response.status_code == 401
    assert response.json()["error"] == {
        "code": "INVALID_CREDENTIALS",
        "message": "Email or password is incorrect.",
    }


def test_login_me_logout_updates_session_cookie(seeded_client):
    login_response = login(seeded_client, "admin")
    assert login_response.status_code == 200
    assert "sigatacloban_session" in seeded_client.cookies

    me_response = seeded_client.get("/auth/me")
    assert me_response.status_code == 200
    assert me_response.json()["email"] == "admin@bfp.gov.ph"

    logout_response = seeded_client.post("/auth/logout", headers=CSRF)
    assert logout_response.status_code == 204
    assert "sigatacloban_session" not in seeded_client.cookies
    assert seeded_client.get("/auth/me").status_code == 401


def test_logged_out_users_request_is_401(seeded_client):
    response = seeded_client.get("/users")
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "NOT_AUTHENTICATED"


def test_analyst_cannot_list_or_create_users(seeded_client):
    assert login(seeded_client, "analyst").status_code == 200

    list_response = seeded_client.get("/users")
    assert list_response.status_code == 403

    create_response = seeded_client.post(
        "/users",
        json={
            "full_name": "Test User",
            "email": "test@bfp.gov.ph",
            "role": "operations",
            "password": "ValidPass123!",
        },
        headers=CSRF,
    )
    assert create_response.status_code == 403


def test_admin_can_list_search_and_create_users(seeded_client):
    assert login(seeded_client, "admin").status_code == 200

    list_response = seeded_client.get("/users?search=analyst&role=analyst")
    assert list_response.status_code == 200
    assert list_response.json()["total"] == 1

    create_response = seeded_client.post(
        "/users",
        json={
            "full_name": "Test Operations",
            "email": "test.operations@bfp.gov.ph",
            "role": "operations",
            "station_unit": "Operations Command",
            "password": "AnotherValid123!",
        },
        headers=CSRF,
    )
    assert create_response.status_code == 200
    assert create_response.json()["email"] == "test.operations@bfp.gov.ph"


def test_admin_can_update_user_name_and_status(seeded_client):
    assert login(seeded_client, "admin").status_code == 200
    create_response = seeded_client.post(
        "/users",
        json={
            "full_name": "Test Operations",
            "email": "test.operations@bfp.gov.ph",
            "role": "operations",
            "password": "AnotherValid123!",
        },
        headers=CSRF,
    )
    assert create_response.status_code == 200

    update_response = seeded_client.patch(
        f"/users/{create_response.json()['id']}",
        json={"full_name": "Updated Operations", "is_active": False},
        headers=CSRF,
    )
    assert update_response.status_code == 200
    assert update_response.json()["full_name"] == "Updated Operations"
    assert update_response.json()["is_active"] is False
    assert update_response.json()["email_alerts_enabled"] is True


def test_admin_can_update_email_alert_preference(seeded_client):
    assert login(seeded_client, "admin").status_code == 200
    response = seeded_client.patch(
        "/users/2",
        json={"email_alerts_enabled": False},
        headers=CSRF,
    )
    assert response.status_code == 200
    assert response.json()["email_alerts_enabled"] is False


def test_admin_cannot_demote_or_deactivate_themselves(seeded_client):
    assert login(seeded_client, "admin").status_code == 200
    current_user = seeded_client.get("/auth/me").json()

    for changes in ({"role": "prevention"}, {"is_active": False}):
        response = seeded_client.patch(
            f"/users/{current_user['id']}",
            json=changes,
            headers=CSRF,
        )
        assert response.status_code == 409
        assert response.json()["error"]["code"] == "SELF_ADMIN_LOCKOUT"

    deactivate_response = seeded_client.post(
        f"/users/{current_user['id']}/deactivate",
        headers=CSRF,
    )
    assert deactivate_response.status_code == 409
    assert deactivate_response.json()["error"]["code"] == "SELF_ADMIN_LOCKOUT"

    still_active = seeded_client.get("/auth/me").json()
    assert still_active["role"] == "admin"
    assert still_active["is_active"] is True


def test_csrf_header_required_for_mutating_requests(seeded_client):
    assert login(seeded_client, "admin").status_code == 200
    response = seeded_client.post("/auth/logout")
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "CSRF_HEADER_REQUIRED"


def test_permission_matrix_role_denials(seeded_client):
    for role in ("prevention", "operations", "analyst"):
        assert login(seeded_client, role).status_code == 200
        response = seeded_client.get("/users")
        assert response.status_code == 403
        seeded_client.post("/auth/logout", headers=CSRF)


def test_login_is_rate_limited_after_five_failures(seeded_client):
    from app.auth import login_failures

    login_failures.clear()
    for _ in range(5):
        response = seeded_client.post(
            "/auth/login",
            json={"email": "admin@bfp.gov.ph", "password": "wrong-password"},
            headers=CSRF,
        )
        assert response.status_code == 401

    response = seeded_client.post(
        "/auth/login",
        json={"email": "admin@bfp.gov.ph", "password": "ValidPass123!"},
        headers=CSRF,
    )
    assert response.status_code == 429
    assert response.json()["error"]["code"] == "LOGIN_RATE_LIMITED"
