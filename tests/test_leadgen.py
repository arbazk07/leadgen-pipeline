from __future__ import annotations

from datetime import datetime
import importlib
import os
from pathlib import Path

from cryptography.fernet import Fernet
import httpx
import pytest
from sqlalchemy import select

from backend.utils.crypto import decrypt_password, encrypt_password, is_encrypted, reset_cipher_cache
from backend.utils.url_guard import UnsafeURLError, validate_scrape_url


def test_fernet_crypto_roundtrip_and_production_guard(monkeypatch):
    key1 = Fernet.generate_key().decode()
    key2 = Fernet.generate_key().decode()
    monkeypatch.setenv("CREDENTIAL_ENCRYPTION_KEY", key1)
    monkeypatch.setenv("ENVIRONMENT", "production")
    reset_cipher_cache()

    token = encrypt_password("super-secret-smtp-pass")
    assert is_encrypted(token)
    assert token != "super-secret-smtp-pass"
    assert decrypt_password(token) == "super-secret-smtp-pass"

    # Wrong key fails cleanly
    monkeypatch.setenv("CREDENTIAL_ENCRYPTION_KEY", key2)
    reset_cipher_cache()
    with pytest.raises(ValueError):
        decrypt_password(token)

    # Missing key in production fails fast
    monkeypatch.delenv("CREDENTIAL_ENCRYPTION_KEY", raising=False)
    reset_cipher_cache()
    with pytest.raises(RuntimeError):
        encrypt_password("x")
    reset_cipher_cache()


@pytest.mark.parametrize(
    "bad_url",
    [
        "",
        "file:///etc/passwd",
        "javascript:alert(1)",
        "http://127.0.0.1:8000/admin",
        "http://localhost/secret",
        "http://169.254.169.254/latest/meta-data/",
        "http://10.0.0.5/internal",
        "http://192.168.1.1/",
        "https://user:pass@example.com",
    ],
)
def test_ssrf_url_guard_blocks_unsafe_targets(bad_url):
    with pytest.raises(UnsafeURLError):
        validate_scrape_url(bad_url, resolve_dns=False)


def test_ssrf_url_guard_accepts_public_urls():
    assert validate_scrape_url("example.com", resolve_dns=False) == "https://example.com"
    assert validate_scrape_url("https://acme.io/pricing", resolve_dns=False) == "https://acme.io/pricing"


@pytest.mark.asyncio
async def test_api_auth_encrypted_creds_stats_and_suppression(tmp_path: Path, monkeypatch):
    db_file = tmp_path / "test_leadgen.db"
    fernet_key = Fernet.generate_key().decode()
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{db_file.as_posix()}")
    monkeypatch.setenv("CREDENTIAL_ENCRYPTION_KEY", fernet_key)
    monkeypatch.setenv("API_AUTH_TOKEN", "test-secret-token")
    monkeypatch.setenv("ENVIRONMENT", "development")
    reset_cipher_cache()

    import backend.db.session as session_mod
    import backend.api.routes as routes_mod

    importlib.reload(session_mod)
    importlib.reload(routes_mod)

    await session_mod.init_db()
    app = routes_mod.app
    headers = {"Authorization": "Bearer test-secret-token"}

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        # Health is public
        health = await client.get("/health")
        assert health.status_code == 200

        # Protected routes reject missing/bad auth
        unauth = await client.get("/api/leads")
        assert unauth.status_code == 401
        bad_auth = await client.get("/api/leads", headers={"X-API-Key": "wrong"})
        assert bad_auth.status_code == 401

        # Add credential -> stored encrypted at rest
        cred_resp = await client.post(
            "/api/credentials",
            headers=headers,
            json={
                "label": "inbox-1",
                "email_address": "outreach@example.com",
                "smtp_host": "smtp.example.com",
                "smtp_port": 587,
                "smtp_username": "outreach@example.com",
                "smtp_password": "plaintext-password-123",
                "is_warmed_up": True,
                "daily_limit": 25,
            },
        )
        assert cred_resp.status_code == 201
        cred_id = cred_resp.json()["id"]

        async with session_mod.get_async_session() as s:
            from backend.db.models import EmailCredential, Lead, LeadStatus

            cred = await s.get(EmailCredential, cred_id)
            assert cred is not None
            assert is_encrypted(cred.smtp_password)
            assert cred.smtp_password != "plaintext-password-123"
            assert decrypt_password(cred.smtp_password) == "plaintext-password-123"

            # Seed two SENT leads (one replied) + one PENDING_REVIEW lead
            s.add_all(
                [
                    Lead(
                        target_url="https://alpha.example.com",
                        company_name="Alpha",
                        status=LeadStatus.SENT,
                        reply_received=True,
                        created_at=datetime.utcnow(),
                        updated_at=datetime.utcnow(),
                    ),
                    Lead(
                        target_url="https://beta.example.com",
                        company_name="Beta",
                        status=LeadStatus.SENT,
                        reply_received=False,
                        created_at=datetime.utcnow(),
                        updated_at=datetime.utcnow(),
                    ),
                    Lead(
                        target_url="https://gamma.example.com",
                        company_name="Gamma",
                        status=LeadStatus.PENDING_REVIEW,
                        created_at=datetime.utcnow(),
                        updated_at=datetime.utcnow(),
                    ),
                ]
            )

        # Filtered lead query (verifies status filtering works cleanly)
        pending = await client.get("/api/leads?status=pending_review&limit=100", headers=headers)
        assert pending.status_code == 200
        assert len(pending.json()) == 1
        assert pending.json()[0]["company_name"] == "Gamma"

        # Analytics uses enum .value ("sent") and calculates 50.0% reply rate
        stats = await client.get("/api/stats", headers=headers)
        assert stats.status_code == 200
        body = stats.json()
        assert body["total_leads"] == 3
        assert body["by_status"]["sent"] == 2
        assert body["reply_rate"] == 50.0

        # SSRF blocked on import endpoint
        bad_import = await client.post(
            "/api/pipeline/import",
            headers=headers,
            json={"urls": ["http://169.254.169.254/latest/meta-data/"], "run_pipeline": False},
        )
        assert bad_import.status_code == 400

        # Suppression CRUD + compliance check
        sup = await client.post(
            "/api/suppression",
            headers=headers,
            json={"email_or_domain": "@blocked-domain.com", "reason": "unsubscribe"},
        )
        assert sup.status_code == 201

        sup_list = await client.get("/api/suppression", headers=headers)
        assert sup_list.status_code == 200
        assert len(sup_list.json()) == 1

    # Verify SMTPRotator suppression guard & footer helper
    from backend.services.smtp_rotator import SMTPRotator

    with session_mod.get_sync_session() as sync_s:
        assert SMTPRotator.is_suppressed(sync_s, "ceo@blocked-domain.com") is True
        assert SMTPRotator.is_suppressed(sync_s, "ceo@allowed.com") is False

    footered = SMTPRotator.append_compliance_footer("Quick note about your site.", "a@b.com")
    assert "opt out" in footered.lower()
