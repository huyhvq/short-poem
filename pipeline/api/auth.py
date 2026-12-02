"""Xác thực OIDC với Pocket ID (Authorization Code + PKCE + cookie session ký HMAC)."""
from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import json
import secrets
import time
from dataclasses import dataclass
from typing import Any
from urllib.parse import quote, urlencode

import httpx
import jwt
from fastapi import APIRouter, FastAPI, Request
from fastapi.responses import JSONResponse, RedirectResponse

from ..config import Config

SESSION_COOKIE_NAME = "short_poem_session"
TX_COOKIE_NAME = "short_poem_oidc_tx"
TX_TTL_SEC = 600
ALLOWED_JWT_ALGS = frozenset(
    {
        "RS256",
        "RS384",
        "RS512",
        "ES256",
        "ES384",
        "ES512",
        "PS256",
        "PS384",
        "PS512",
        "EdDSA",
    }
)
PUBLIC_PATHS = frozenset(
    {
        "/",
        "/auth/login",
        "/auth/callback",
        "/auth/logout",
        "/api/health",
    }
)


class OIDCConfigError(RuntimeError):
    """Cấu hình OIDC thiếu hoặc không hợp lệ."""


class OIDCAuthError(RuntimeError):
    """Lỗi giao tiếp hoặc xác thực token OIDC."""


class OIDCAccessDeniedError(OIDCAuthError):
    """Người dùng xác thực thành công nhưng không có quyền truy cập."""


@dataclass(frozen=True)
class AuthUser:
    sub: str
    name: str = ""
    email: str = ""
    groups: tuple[str, ...] = ()

    def to_owner_dict(self) -> dict[str, str]:
        owner = {"sub": self.sub}
        if self.name:
            owner["name"] = self.name
        if self.email:
            owner["email"] = self.email
        return owner

    def to_public_dict(self) -> dict[str, Any]:
        return {
            "sub": self.sub,
            "name": self.name,
            "email": self.email,
            "groups": list(self.groups),
        }


def validate_oidc_config(config: Config) -> None:
    """Kiểm tra cấu hình OIDC ngay khi khởi tạo app; fail-fast nếu thiếu."""
    if not config.oidc_enabled:
        return
    if not (
        config.oidc_issuer_url.startswith("https://")
        or config.oidc_issuer_url.startswith("http://")
    ):
        raise OIDCConfigError(
            "OIDC_ISSUER_URL phải bắt đầu bằng https:// hoặc http://."
        )
    if not config.oidc_client_id:
        raise OIDCConfigError(
            "thiếu OIDC_CLIENT_ID: cần set OIDC_CLIENT_ID khi bật OIDC_ISSUER_URL."
        )
    if not config.oidc_session_secret:
        raise OIDCConfigError(
            "thiếu OIDC_SESSION_SECRET: cần set secret ký cookie session khi bật OIDC_ISSUER_URL."
        )
    if config.oidc_session_ttl_sec <= 0:
        raise OIDCConfigError("OIDC_SESSION_TTL_SEC phải lớn hơn 0.")


def _b64url_encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _b64url_decode(raw: str) -> bytes:
    padding = "=" * (-len(raw) % 4)
    return base64.urlsafe_b64decode(raw + padding)


def _pkce_challenge(verifier: str) -> str:
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    return _b64url_encode(digest)


def sanitize_next_path(raw: str | None) -> str:
    """Chỉ cho phép đường dẫn nội bộ tương đối để tránh open redirect."""
    if not raw:
        return "/"
    candidate = raw.strip()
    if not candidate.startswith("/") or candidate.startswith("//") or "\\" in candidate:
        return "/"
    return candidate


def is_secure_request(request: Request, config: Config) -> bool:
    if config.app_base_url:
        return config.app_base_url.startswith("https://")
    forwarded_proto = (request.headers.get("x-forwarded-proto") or "").split(",")[0].strip().lower()
    if forwarded_proto:
        return forwarded_proto == "https"
    return request.url.scheme == "https"


def resolve_redirect_uri(request: Request, config: Config) -> str:
    if config.app_base_url:
        return f"{config.app_base_url}/auth/callback"
    return str(request.url_for("auth_callback"))


class SignedCookieCodec:
    """Đóng gói và kiểm chứng cookie JSON ký HMAC-SHA256 kèm TTL."""

    def __init__(self, secret: str) -> None:
        self._secret = secret.encode("utf-8")

    def dumps(self, payload: dict[str, Any], *, ttl_sec: int, now: int | None = None) -> str:
        issued_at = int(time.time()) if now is None else int(now)
        envelope = dict(payload)
        envelope["exp"] = issued_at + int(ttl_sec)
        body = json.dumps(envelope, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
        body_b64 = _b64url_encode(body)
        sig = hmac.new(self._secret, body_b64.encode("ascii"), hashlib.sha256).digest()
        return f"{body_b64}.{_b64url_encode(sig)}"

    def loads(self, token: str | None, *, now: int | None = None) -> dict[str, Any] | None:
        if not token or "." not in token:
            return None
        parts = token.split(".")
        if len(parts) != 2:
            return None
        body_b64, sig_b64 = parts
        try:
            expected_sig = hmac.new(
                self._secret, body_b64.encode("ascii"), hashlib.sha256
            ).digest()
            provided_sig = _b64url_decode(sig_b64)
        except Exception:  # noqa: BLE001 - malformed base64/ascii
            return None
        if not hmac.compare_digest(expected_sig, provided_sig):
            return None
        try:
            data = json.loads(_b64url_decode(body_b64).decode("utf-8"))
        except Exception:  # noqa: BLE001 - malformed JSON/UTF-8
            return None
        if not isinstance(data, dict):
            return None
        current_time = int(time.time()) if now is None else int(now)
        try:
            exp = int(data.get("exp", 0))
        except (TypeError, ValueError):
            return None
        if exp <= current_time:
            return None
        return data

    def dump_user(self, user: AuthUser, *, ttl_sec: int, now: int | None = None) -> str:
        return self.dumps(
            {
                "sub": user.sub,
                "name": user.name,
                "email": user.email,
                "groups": list(user.groups),
            },
            ttl_sec=ttl_sec,
            now=now,
        )

    def load_user(self, token: str | None, *, now: int | None = None) -> AuthUser | None:
        data = self.loads(token, now=now)
        if not data:
            return None
        sub = str(data.get("sub") or "").strip()
        if not sub:
            return None
        raw_groups = data.get("groups") or []
        groups = (
            tuple(str(item) for item in raw_groups if str(item).strip())
            if isinstance(raw_groups, list)
            else ()
        )
        return AuthUser(
            sub=sub,
            name=str(data.get("name") or ""),
            email=str(data.get("email") or ""),
            groups=groups,
        )


def _extract_groups(claims: dict[str, Any]) -> tuple[str, ...]:
    raw = claims.get("groups")
    if isinstance(raw, (list, tuple)):
        return tuple(str(item).strip() for item in raw if str(item).strip())
    if isinstance(raw, str) and raw.strip():
        return (raw.strip(),)
    return ()


def _pick_display_name(claims: dict[str, Any]) -> str:
    for key in ("name", "preferred_username", "given_name", "nickname", "email"):
        val = str(claims.get(key) or "").strip()
        if val:
            return val
    return ""


class PocketIDOIDCClient:
    """OIDC client dùng httpx cho Pocket ID (discovery, PKCE, JWKS, userinfo)."""

    def __init__(
        self,
        config: Config,
        *,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        self._config = config
        self._owns_client = http_client is None
        self._http = http_client or httpx.AsyncClient(timeout=10.0)
        self._lock = asyncio.Lock()
        self._discovery: dict[str, Any] | None = None
        self._jwks: list[dict[str, Any]] | None = None

    async def aclose(self) -> None:
        if self._owns_client:
            await self._http.aclose()

    async def get_discovery(self, *, force_refresh: bool = False) -> dict[str, Any]:
        async with self._lock:
            if self._discovery is not None and not force_refresh:
                return self._discovery
            url = f"{self._config.oidc_issuer_url}/.well-known/openid-configuration"
            try:
                resp = await self._http.get(url)
                resp.raise_for_status()
                doc = resp.json()
            except Exception as exc:
                raise OIDCAuthError(f"Không tải được OIDC discovery từ {url}: {exc}") from exc
            if not isinstance(doc, dict):
                raise OIDCAuthError("OIDC discovery không trả về JSON object.")
            issuer = str(doc.get("issuer") or "").rstrip("/")
            if issuer and issuer != self._config.oidc_issuer_url.rstrip("/"):
                raise OIDCAuthError(
                    f"OIDC issuer không khớp: nhận {issuer!r}, mong đợi {self._config.oidc_issuer_url!r}."
                )
            for key in ("authorization_endpoint", "token_endpoint", "jwks_uri"):
                if not doc.get(key):
                    raise OIDCAuthError(f"OIDC discovery thiếu trường {key!r}.")
            self._discovery = doc
            return doc

    async def _get_jwks(self, jwks_uri: str, *, force_refresh: bool = False) -> list[dict[str, Any]]:
        async with self._lock:
            if self._jwks is not None and not force_refresh:
                return self._jwks
            try:
                resp = await self._http.get(jwks_uri)
                resp.raise_for_status()
                payload = resp.json()
            except Exception as exc:
                raise OIDCAuthError(f"Không tải được JWKS từ {jwks_uri}: {exc}") from exc
            keys = payload.get("keys") if isinstance(payload, dict) else None
            if not isinstance(keys, list) or not keys:
                raise OIDCAuthError("JWKS rỗng hoặc không hợp lệ.")
            self._jwks = [k for k in keys if isinstance(k, dict)]
            return self._jwks

    async def _resolve_signing_key(
        self,
        jwks_uri: str,
        id_token: str,
    ) -> tuple[Any, str]:
        try:
            header = jwt.get_unverified_header(id_token)
        except jwt.PyJWTError as exc:
            raise OIDCAuthError(f"ID token header không hợp lệ: {exc}") from exc
        alg = str(header.get("alg") or "")
        if alg not in ALLOWED_JWT_ALGS:
            raise OIDCAuthError(f"Thuật toán ký ID token không được hỗ trợ: {alg!r}")
        kid = header.get("kid")

        for force_refresh in (False, True):
            keys = await self._get_jwks(jwks_uri, force_refresh=force_refresh)
            matched = None
            if kid is not None:
                matched = next((k for k in keys if k.get("kid") == kid), None)
            elif len(keys) == 1:
                matched = keys[0]
            if matched is not None:
                try:
                    jwk_obj = jwt.PyJWK.from_dict(matched, algorithm=alg)
                except Exception as exc:
                    raise OIDCAuthError(f"JWK không hợp lệ: {exc}") from exc
                return jwk_obj.key, alg
        raise OIDCAuthError("Không tìm thấy khóa ký phù hợp trong JWKS.")

    async def build_authorization_url(
        self,
        *,
        redirect_uri: str,
        next_path: str = "/",
    ) -> tuple[str, dict[str, Any]]:
        discovery = await self.get_discovery()
        state = secrets.token_urlsafe(24)
        nonce = secrets.token_urlsafe(24)
        code_verifier = secrets.token_urlsafe(48)
        query = urlencode(
            {
                "response_type": "code",
                "client_id": self._config.oidc_client_id,
                "redirect_uri": redirect_uri,
                "scope": self._config.resolved_oidc_scopes(),
                "state": state,
                "nonce": nonce,
                "code_challenge": _pkce_challenge(code_verifier),
                "code_challenge_method": "S256",
            }
        )
        auth_endpoint = str(discovery["authorization_endpoint"])
        sep = "&" if "?" in auth_endpoint else "?"
        tx_payload = {
            "state": state,
            "nonce": nonce,
            "code_verifier": code_verifier,
            "next": sanitize_next_path(next_path),
        }
        return f"{auth_endpoint}{sep}{query}", tx_payload

    async def exchange_and_verify(
        self,
        *,
        code: str,
        redirect_uri: str,
        code_verifier: str,
        expected_nonce: str,
    ) -> AuthUser:
        discovery = await self.get_discovery()
        token_data = {
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": redirect_uri,
            "client_id": self._config.oidc_client_id,
            "code_verifier": code_verifier,
        }
        if self._config.oidc_client_secret:
            token_data["client_secret"] = self._config.oidc_client_secret

        try:
            token_resp = await self._http.post(
                str(discovery["token_endpoint"]),
                data=token_data,
                headers={"Accept": "application/json"},
            )
            token_resp.raise_for_status()
            tokens = token_resp.json()
        except Exception as exc:
            raise OIDCAuthError(f"Đổi authorization code thất bại: {exc}") from exc

        id_token = tokens.get("id_token") if isinstance(tokens, dict) else None
        if not id_token or not isinstance(id_token, str):
            raise OIDCAuthError("Token response thiếu id_token.")

        signing_key, alg = await self._resolve_signing_key(
            str(discovery["jwks_uri"]), id_token
        )
        expected_issuer = str(discovery.get("issuer") or self._config.oidc_issuer_url)
        try:
            claims = jwt.decode(
                id_token,
                signing_key,
                algorithms=[alg],
                audience=self._config.oidc_client_id,
                issuer=expected_issuer,
                leeway=30,
                options={"require": ["exp", "sub"]},
            )
        except jwt.PyJWTError as exc:
            raise OIDCAuthError(f"ID token không hợp lệ: {exc}") from exc

        token_nonce = str(claims.get("nonce") or "")
        if not token_nonce or not hmac.compare_digest(token_nonce, expected_nonce):
            raise OIDCAuthError("Nonce trong ID token không khớp.")

        sub = str(claims["sub"]).strip()
        name = _pick_display_name(claims)
        email = str(claims.get("email") or "").strip()
        groups = _extract_groups(claims)

        access_token = tokens.get("access_token")
        userinfo_endpoint = discovery.get("userinfo_endpoint")
        need_userinfo = (
            isinstance(access_token, str)
            and bool(access_token)
            and bool(userinfo_endpoint)
            and (
                not name
                or not email
                or (bool(self._config.oidc_allowed_groups) and not groups)
            )
        )
        if need_userinfo:
            try:
                ui_resp = await self._http.get(
                    str(userinfo_endpoint),
                    headers={"Authorization": f"Bearer {access_token}"},
                )
                if ui_resp.status_code == 200:
                    ui_data = ui_resp.json()
                    if isinstance(ui_data, dict) and str(ui_data.get("sub") or "") == sub:
                        name = name or _pick_display_name(ui_data)
                        email = email or str(ui_data.get("email") or "").strip()
                        if not groups:
                            groups = _extract_groups(ui_data)
            except Exception:  # noqa: BLE001 - userinfo là bổ sung không bắt buộc nếu id_token đã đủ sub
                pass

        user = AuthUser(sub=sub, name=name, email=email, groups=groups)
        if self._config.oidc_allowed_groups:
            allowed = set(self._config.oidc_allowed_groups)
            if not (allowed & set(user.groups)):
                raise OIDCAccessDeniedError(
                    "Tài khoản không thuộc nhóm được phép truy cập ứng dụng này."
                )
        return user


def _login_error_redirect(message: str) -> RedirectResponse:
    return RedirectResponse(f"/?error={quote(message)}", status_code=302)


def build_auth_router(
    oidc_client: PocketIDOIDCClient,
    codec: SignedCookieCodec | None,
    config: Config,
) -> APIRouter:
    router = APIRouter()

    @router.get("/auth/login", include_in_schema=False)
    async def auth_login(request: Request, next: str = "/"):  # noqa: A002 - query param name
        if not config.oidc_enabled or codec is None:
            return RedirectResponse("/", status_code=302)
        redirect_uri = resolve_redirect_uri(request, config)
        try:
            auth_url, tx_payload = await oidc_client.build_authorization_url(
                redirect_uri=redirect_uri,
                next_path=next,
            )
        except OIDCAuthError as exc:
            return _login_error_redirect(str(exc))

        response = RedirectResponse(auth_url, status_code=302)
        response.set_cookie(
            key=TX_COOKIE_NAME,
            value=codec.dumps(tx_payload, ttl_sec=TX_TTL_SEC),
            max_age=TX_TTL_SEC,
            httponly=True,
            samesite="lax",
            secure=is_secure_request(request, config),
            path="/",
        )
        return response

    @router.get("/auth/callback", name="auth_callback", include_in_schema=False)
    async def auth_callback(
        request: Request,
        code: str | None = None,
        state: str | None = None,
        error: str | None = None,
        error_description: str | None = None,
    ):
        if not config.oidc_enabled or codec is None:
            return RedirectResponse("/", status_code=302)

        secure = is_secure_request(request, config)
        if error:
            detail = error_description or error
            resp = _login_error_redirect(f"Pocket ID từ chối đăng nhập: {detail}")
            resp.delete_cookie(TX_COOKIE_NAME, path="/")
            return resp

        tx = codec.loads(request.cookies.get(TX_COOKIE_NAME))
        if not tx or not code or not state:
            resp = _login_error_redirect("Phiên đăng nhập đã hết hạn hoặc thiếu tham số OIDC.")
            resp.delete_cookie(TX_COOKIE_NAME, path="/")
            return resp

        if not hmac.compare_digest(str(state), str(tx.get("state") or "")):
            resp = _login_error_redirect("Tham số state OIDC không khớp.")
            resp.delete_cookie(TX_COOKIE_NAME, path="/")
            return resp

        try:
            user = await oidc_client.exchange_and_verify(
                code=code,
                redirect_uri=resolve_redirect_uri(request, config),
                code_verifier=str(tx.get("code_verifier") or ""),
                expected_nonce=str(tx.get("nonce") or ""),
            )
        except OIDCAccessDeniedError as exc:
            resp = _login_error_redirect(str(exc))
            resp.delete_cookie(TX_COOKIE_NAME, path="/")
            return resp
        except OIDCAuthError as exc:
            resp = _login_error_redirect(str(exc))
            resp.delete_cookie(TX_COOKIE_NAME, path="/")
            return resp

        session_token = codec.dump_user(user, ttl_sec=config.oidc_session_ttl_sec)
        resp = RedirectResponse(sanitize_next_path(tx.get("next")), status_code=302)
        resp.delete_cookie(TX_COOKIE_NAME, path="/")
        resp.set_cookie(
            key=SESSION_COOKIE_NAME,
            value=session_token,
            max_age=config.oidc_session_ttl_sec,
            httponly=True,
            samesite="lax",
            secure=secure,
            path="/",
        )
        return resp

    @router.post("/auth/logout", include_in_schema=False)
    async def auth_logout():
        resp = RedirectResponse("/", status_code=303)
        resp.delete_cookie(SESSION_COOKIE_NAME, path="/")
        resp.delete_cookie(TX_COOKIE_NAME, path="/")
        return resp

    @router.get("/api/auth/me")
    async def auth_me(request: Request):
        user: AuthUser | None = getattr(request.state, "user", None)
        return {
            "oidc_enabled": config.oidc_enabled,
            "authenticated": user is not None,
            "user": user.to_public_dict() if user is not None else None,
        }

    return router


def register_auth_middleware(
    app: FastAPI,
    config: Config,
    codec: SignedCookieCodec | None,
) -> None:
    """Middleware đọc session cookie và chặn request chưa đăng nhập khi OIDC bật."""

    @app.middleware("http")
    async def oidc_auth_middleware(request: Request, call_next):
        user: AuthUser | None = None
        if config.oidc_enabled and codec is not None:
            user = codec.load_user(request.cookies.get(SESSION_COOKIE_NAME))
        request.state.user = user

        if config.oidc_enabled and user is None:
            path = request.url.path
            if path not in PUBLIC_PATHS:
                return JSONResponse(
                    status_code=401,
                    content={"detail": "Yêu cầu đăng nhập Pocket ID."},
                )
        return await call_next(request)
