"""Tests tích hợp Pocket ID OIDC (Authorization Code + PKCE, session cookie, created_by)."""
from __future__ import annotations

import hashlib
import base64
import json
import time
from urllib.parse import parse_qs, urlparse

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient

from pipeline.api import create_app
from pipeline.api.auth import OIDCConfigError, SESSION_COOKIE_NAME, SignedCookieCodec
from pipeline.config import Config
from pipeline.fakes import FakeASRProvider, FakeTextProvider, FakeTTSProvider

ISSUER = "https://id.example.com"
CLIENT_ID = "short-poem-client"
CLIENT_SECRET = "super-secret-value"
SESSION_SECRET = "session-hmac-secret-key"


def _make_rsa_jwk(kid: str = "key-1"):
    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    public_jwk = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(private_key.public_key()))
    public_jwk["kid"] = kid
    public_jwk["use"] = "sig"
    public_jwk["alg"] = "RS256"
    return private_key, public_jwk


class FakePocketIDTransport:
    """MockTransport giả lập Pocket ID discovery, JWKS, token và userinfo endpoints."""

    def __init__(
        self,
        *,
        issuer: str = ISSUER,
        kid: str = "key-1",
        sub: str = "user-123",
        name: str = "Lan Anh",
        email: str = "lananh@example.com",
        groups: list[str] | None = None,
        omit_profile_in_id_token: bool = False,
        override_nonce: str | None = None,
        sign_with_wrong_key: bool = False,
    ) -> None:
        self.issuer = issuer
        self.kid = kid
        self.sub = sub
        self.name = name
        self.email = email
        self.groups = ["admins"] if groups is None else groups
        self.omit_profile_in_id_token = omit_profile_in_id_token
        self.override_nonce = override_nonce
        self.sign_with_wrong_key = sign_with_wrong_key

        self.private_key, self.public_jwk = _make_rsa_jwk(kid)
        self.wrong_private_key, _ = _make_rsa_jwk("wrong-key")
        self.issued_codes: dict[str, dict[str, str]] = {}
        self.token_requests: list[dict[str, str]] = []

    def issue_code(self, *, nonce: str, code_challenge: str) -> str:
        code = f"code-{len(self.issued_codes) + 1}"
        self.issued_codes[code] = {
            "nonce": nonce,
            "code_challenge": code_challenge,
        }
        return code

    def handler(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/.well-known/openid-configuration":
            return httpx.Response(
                200,
                json={
                    "issuer": self.issuer,
                    "authorization_endpoint": f"{self.issuer}/authorize",
                    "token_endpoint": f"{self.issuer}/api/oidc/token",
                    "userinfo_endpoint": f"{self.issuer}/api/oidc/userinfo",
                    "jwks_uri": f"{self.issuer}/.well-known/jwks.json",
                    "end_session_endpoint": f"{self.issuer}/api/oidc/end-session",
                },
            )
        if path == "/.well-known/jwks.json":
            return httpx.Response(200, json={"keys": [self.public_jwk]})
        if path == "/api/oidc/token":
            form = {
                k: v[0]
                for k, v in parse_qs(request.content.decode("utf-8"), keep_blank_values=True).items()
            }
            self.token_requests.append(form)
            code = form.get("code", "")
            record = self.issued_codes.get(code)
            if record is None:
                return httpx.Response(400, json={"error": "invalid_grant"})
            verifier = form.get("code_verifier", "")
            digest = hashlib.sha256(verifier.encode("ascii")).digest()
            challenge = base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")
            if challenge != record["code_challenge"]:
                return httpx.Response(400, json={"error": "invalid_pkce"})

            now = int(time.time())
            claims: dict[str, object] = {
                "iss": self.issuer,
                "sub": self.sub,
                "aud": form.get("client_id"),
                "exp": now + 300,
                "iat": now,
                "nonce": self.override_nonce
                if self.override_nonce is not None
                else record["nonce"],
            }
            if not self.omit_profile_in_id_token:
                claims["name"] = self.name
                claims["email"] = self.email
                claims["groups"] = self.groups

            key = self.wrong_private_key if self.sign_with_wrong_key else self.private_key
            id_token = jwt.encode(
                claims,
                key,
                algorithm="RS256",
                headers={"kid": self.kid},
            )
            return httpx.Response(
                200,
                json={
                    "access_token": "access-token-123",
                    "token_type": "Bearer",
                    "id_token": id_token,
                },
            )
        if path == "/api/oidc/userinfo":
            return httpx.Response(
                200,
                json={
                    "sub": self.sub,
                    "name": self.name,
                    "email": self.email,
                    "groups": self.groups,
                },
            )
        return httpx.Response(404, json={"error": "not_found"})


def _oidc_config(**overrides) -> Config:
    base = Config(
        oidc_issuer_url=ISSUER,
        oidc_client_id=CLIENT_ID,
        oidc_client_secret=CLIENT_SECRET,
        oidc_session_secret=SESSION_SECRET,
        app_base_url="https://poem.example.com",
    )
    for key, value in overrides.items():
        setattr(base, key, value)
    return base


def _make_app(tmp_path, *, config: Config, transport: FakePocketIDTransport | None = None):
    http_client = (
        httpx.AsyncClient(transport=httpx.MockTransport(transport.handler))
        if transport is not None
        else None
    )
    return create_app(
        config=config,
        tts_provider=FakeTTSProvider(),
        asr_provider=FakeASRProvider(),
        text_provider=FakeTextProvider(),
        jobs_root=tmp_path / "jobs",
        cache_root=tmp_path / "cache",
        oidc_http_client=http_client,
        start_worker=False,
    )


def _complete_login(client: TestClient, pocket_id: FakePocketIDTransport, next_path: str = "/"):
    login_resp = client.get("/auth/login", params={"next": next_path}, follow_redirects=False)
    assert login_resp.status_code == 302
    location = urlparse(login_resp.headers["location"])
    assert f"{location.scheme}://{location.netloc}{location.path}" == f"{ISSUER}/authorize"
    params = {k: v[0] for k, v in parse_qs(location.query).items()}
    assert params["response_type"] == "code"
    assert params["client_id"] == CLIENT_ID
    assert params["redirect_uri"] == "https://poem.example.com/auth/callback"
    assert params["code_challenge_method"] == "S256"

    code = pocket_id.issue_code(
        nonce=params["nonce"],
        code_challenge=params["code_challenge"],
    )
    return client.get(
        "/auth/callback",
        params={"code": code, "state": params["state"]},
        follow_redirects=False,
    )


def test_config_loads_oidc_fields_and_validates(tmp_path, monkeypatch):
    for var in (
        "OIDC_ISSUER_URL",
        "OIDC_CLIENT_ID",
        "OIDC_CLIENT_SECRET",
        "OIDC_SESSION_SECRET",
        "OIDC_SCOPES",
        "OIDC_ALLOWED_GROUPS",
        "OIDC_SESSION_TTL_SEC",
        "APP_BASE_URL",
    ):
        monkeypatch.delenv(var, raising=False)

    env_path = tmp_path / ".env"
    env_path.write_text(
        "\n".join(
            [
                f"OIDC_ISSUER_URL={ISSUER}/",
                f"OIDC_CLIENT_ID={CLIENT_ID}",
                f"OIDC_CLIENT_SECRET={CLIENT_SECRET}",
                f"OIDC_SESSION_SECRET={SESSION_SECRET}",
                "OIDC_ALLOWED_GROUPS=admins, family",
                "OIDC_SESSION_TTL_SEC=3600",
                "APP_BASE_URL=https://poem.example.com/",
            ]
        ),
        encoding="utf-8",
    )
    cfg = Config.load(env_path=env_path)
    assert cfg.oidc_enabled is True
    assert cfg.oidc_issuer_url == ISSUER
    assert cfg.app_base_url == "https://poem.example.com"
    assert cfg.oidc_allowed_groups == ("admins", "family")
    assert cfg.oidc_session_ttl_sec == 3600
    assert cfg.resolved_oidc_scopes() == "openid profile email groups"

    with pytest.raises(OIDCConfigError, match="OIDC_CLIENT_ID"):
        _make_app(tmp_path, config=Config(oidc_issuer_url=ISSUER, oidc_session_secret=SESSION_SECRET))
    with pytest.raises(OIDCConfigError, match="OIDC_SESSION_SECRET"):
        _make_app(tmp_path, config=Config(oidc_issuer_url=ISSUER, oidc_client_id=CLIENT_ID))
    with pytest.raises(OIDCConfigError, match="OIDC_ISSUER_URL"):
        _make_app(
            tmp_path,
            config=Config(
                oidc_issuer_url="id.example.com",
                oidc_client_id=CLIENT_ID,
                oidc_session_secret=SESSION_SECRET,
            ),
        )


def test_unauthenticated_requests_are_gated_when_oidc_enabled(tmp_path):
    pocket_id = FakePocketIDTransport()
    app = _make_app(tmp_path, config=_oidc_config(), transport=pocket_id)
    with TestClient(app) as client:
        root = client.get("/")
        assert root.status_code == 200
        assert "Đăng nhập với Pocket ID" in root.text
        assert 'id="poem-input"' not in root.text
        assert root.headers.get("cache-control") == "no-store"

        health = client.get("/api/health")
        assert health.status_code == 200
        assert set(health.json()) == {"status"}

        for method, path in (
            ("GET", "/api/auth/me"),
            ("GET", "/api/presets"),
            ("GET", "/api/jobs"),
            ("POST", "/api/render"),
            ("GET", "/static/app.js"),
        ):
            resp = client.request(method, path)
            assert resp.status_code == 401, f"{method} {path} -> {resp.status_code}"


def test_pocket_id_login_flow_records_created_by_and_logout(tmp_path):
    pocket_id = FakePocketIDTransport()
    app = _make_app(tmp_path, config=_oidc_config(), transport=pocket_id)
    with TestClient(app, base_url="https://poem.example.com") as client:
        cb = _complete_login(client, pocket_id, next_path="/?job=1")
        assert cb.status_code == 302
        assert cb.headers["location"] == "/?job=1"
        assert SESSION_COOKIE_NAME in client.cookies

        root = client.get("/")
        assert root.status_code == 200
        assert 'id="poem-input"' in root.text

        me = client.get("/api/auth/me")
        assert me.status_code == 200
        assert me.json() == {
            "oidc_enabled": True,
            "authenticated": True,
            "user": {
                "sub": "user-123",
                "name": "Lan Anh",
                "email": "lananh@example.com",
                "groups": ["admins"],
            },
        }

        health = client.get("/api/health")
        assert health.status_code == 200
        assert set(health.json()) == {"ffmpeg", "music_ready", "provider_key", "status"}

        render_resp = client.post(
            "/api/render",
            json={
                "poem": "Trăm năm trong cõi người ta\nChữ tài chữ mệnh khéo là ghét nhau",
                "takes": 1,
                "mix_preset": "san_khau_kho",
            },
        )
        assert render_resp.status_code == 202
        job_id = render_resp.json()["job_id"]

        job_payload = client.get(f"/api/jobs/{job_id}").json()
        assert job_payload["created_by"] == {
            "sub": "user-123",
            "name": "Lan Anh",
            "email": "lananh@example.com",
        }

        recent_jobs = client.get("/api/jobs").json()["jobs"]
        assert recent_jobs[0]["created_by"] == {
            "sub": "user-123",
            "name": "Lan Anh",
            "email": "lananh@example.com",
        }

        logout = client.post("/auth/logout", follow_redirects=False)
        assert logout.status_code == 303
        assert logout.headers["location"] == "/"

        assert client.get("/api/presets").status_code == 401
        assert "Đăng nhập với Pocket ID" in client.get("/").text


def test_public_client_without_secret_and_userinfo_enrichment(tmp_path):
    pocket_id = FakePocketIDTransport(
        omit_profile_in_id_token=True,
        groups=["poets"],
    )
    cfg = _oidc_config(
        oidc_client_secret="",
        oidc_allowed_groups=("poets",),
    )
    app = _make_app(tmp_path, config=cfg, transport=pocket_id)
    with TestClient(app, base_url="https://poem.example.com") as client:
        cb = _complete_login(client, pocket_id, next_path="https://evil.example/steal")
        assert cb.status_code == 302
        # Open redirect bị chặn, fallback về "/"
        assert cb.headers["location"] == "/"
        assert "client_secret" not in pocket_id.token_requests[0]

        me = client.get("/api/auth/me").json()
        assert me["user"] == {
            "sub": "user-123",
            "name": "Lan Anh",
            "email": "lananh@example.com",
            "groups": ["poets"],
        }


def test_oidc_rejects_bad_state_nonce_signature_and_group(tmp_path):
    # 1. Bad state
    pocket_id = FakePocketIDTransport()
    app = _make_app(tmp_path, config=_oidc_config(), transport=pocket_id)
    with TestClient(app, base_url="https://poem.example.com") as client:
        client.get("/auth/login", follow_redirects=False)
        bad_state = client.get(
            "/auth/callback",
            params={"code": "abc", "state": "wrong-state"},
            follow_redirects=False,
        )
        assert bad_state.status_code == 302
        assert bad_state.headers["location"].startswith("/?error=")
        assert SESSION_COOKIE_NAME not in client.cookies

    # 2. Bad nonce
    bad_nonce_idp = FakePocketIDTransport(override_nonce="tampered-nonce")
    app_nonce = _make_app(tmp_path, config=_oidc_config(), transport=bad_nonce_idp)
    with TestClient(app_nonce, base_url="https://poem.example.com") as client:
        cb = _complete_login(client, bad_nonce_idp)
        assert cb.status_code == 302
        assert "error=" in cb.headers["location"]
        assert SESSION_COOKIE_NAME not in client.cookies

    # 3. Untrusted JWT signature
    bad_sig_idp = FakePocketIDTransport(sign_with_wrong_key=True)
    app_sig = _make_app(tmp_path, config=_oidc_config(), transport=bad_sig_idp)
    with TestClient(app_sig, base_url="https://poem.example.com") as client:
        cb = _complete_login(client, bad_sig_idp)
        assert cb.status_code == 302
        assert "error=" in cb.headers["location"]
        assert SESSION_COOKIE_NAME not in client.cookies

    # 4. Disallowed group
    group_idp = FakePocketIDTransport(groups=["guests"])
    app_group = _make_app(
        tmp_path,
        config=_oidc_config(oidc_allowed_groups=("admins",)),
        transport=group_idp,
    )
    with TestClient(app_group, base_url="https://poem.example.com") as client:
        cb = _complete_login(client, group_idp)
        assert cb.status_code == 302
        assert "error=" in cb.headers["location"]
        assert SESSION_COOKIE_NAME not in client.cookies


def test_signed_cookie_codec_rejects_expired_and_tampered_tokens():
    codec = SignedCookieCodec(SESSION_SECRET)
    token = codec.dumps({"sub": "u1"}, ttl_sec=60, now=1000)
    assert codec.loads(token, now=1059) is not None
    assert codec.loads(token, now=1060) is None
    assert codec.loads(token + "x", now=1010) is None
    assert codec.loads("not-a-token", now=1010) is None


def test_auth_disabled_mode_exposes_oidc_disabled_status(tmp_path):
    app = _make_app(tmp_path, config=Config())
    with TestClient(app) as client:
        me = client.get("/api/auth/me")
        assert me.status_code == 200
        assert me.json() == {
            "oidc_enabled": False,
            "authenticated": False,
            "user": None,
        }
