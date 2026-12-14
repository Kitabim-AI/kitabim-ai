"""Authentication API endpoints."""

from __future__ import annotations

import html as html_module
import json
import logging
import secrets
from typing import Optional
from urllib.parse import parse_qsl, urlencode, urlparse, urlsplit, urlunsplit

from fastapi import (
    APIRouter,
    Body,
    Depends,
    HTTPException,
    status,
    Response,
    Request,
    Cookie,
)
from fastapi.responses import HTMLResponse, RedirectResponse
from pydantic import BaseModel, ConfigDict, Field
from slowapi import Limiter
from slowapi.util import get_remote_address

from sqlalchemy.ext.asyncio import AsyncSession
from app.db.repositories.system_configs_repository import SystemConfigsRepository
from app.db.session import get_session
from app.models.schemas import RefreshTokenRequest

from auth.dependencies import get_current_user
from auth.email_domain_guard import evaluate_signup_email_domain
from app.core.i18n import t
from auth.jwt_handler import (
    create_access_token,
    create_refresh_token,
    decode_jwt,
    TokenExpiredError,
    TokenInvalidError,
)
from auth.oauth_providers import (
    OAuthState,
    is_admin_email,
    is_placeholder_email,
    create_oauth_state_token,
    decode_oauth_state_token,
)
from auth.mobile_id_tokens import (
    MobileTokenVerificationError,
    VerifiedMobileIdentity,
    verify_apple_identity_token,
    verify_google_id_token,
)
from auth.providers import (
    get_provider,
    get_available_providers,
)
from app.models.user import User, UserPublic, UserRole
from app.services.user_service import (
    get_user_by_provider,
    get_user_by_email,
    create_user,
    update_user_login,
)
from app.services.token_service import (
    store_refresh_token,
    validate_refresh_token,
    revoke_refresh_token,
)
from app.core.config import settings

logger = logging.getLogger(__name__)

router = APIRouter()

# Rate limiter instance
limiter = Limiter(key_func=get_remote_address)

# Cookie settings
OAUTH_STATE_COOKIE = "kitabim_oauth_state"
REFRESH_TOKEN_COOKIE = "kitabim_refresh_token"


def _is_loopback_redirect_uri(uri: str) -> bool:
    """Whether an OAuth redirect_uri targets a literal loopback IP (127.0.0.1 or ::1)."""
    parsed = urlparse(uri)
    return parsed.scheme == "http" and parsed.hostname in ("127.0.0.1", "::1")


def _is_allowed_redirect_uri(uri: str) -> bool:
    """Whether an OAuth post-login redirect_uri is safe to use.

    Accepts anything in CORS_ORIGINS, plus loopback interface redirects
    (RFC 8252 §7.3) for native/CLI clients that bind an ephemeral local
    port each run and so can't be pre-registered. Loopback must be the
    literal 127.0.0.1 / ::1 IP, never the hostname "localhost" — DNS or
    a hosts-file entry could otherwise point it off-box.
    """
    parsed = urlparse(uri)
    if parsed.scheme != "http" and parsed.scheme != "https":
        return False
    if parsed.scheme == "http" and parsed.hostname in ("127.0.0.1", "::1"):
        return True
    allowed_origins = {o.strip() for o in settings.cors_origins.split(",") if o.strip()}
    return f"{parsed.scheme}://{parsed.netloc}" in allowed_origins


@router.get("/me", response_model=UserPublic)
async def get_current_user_profile(
    current_user: User = Depends(get_current_user),
) -> UserPublic:
    """
    Get the current authenticated user's profile.

    Returns:
        UserPublic: The authenticated user's public profile.

    Raises:
        HTTPException 401: If not authenticated.
    """
    return UserPublic(
        id=current_user.id,
        email=current_user.email,
        display_name=current_user.display_name,
        avatar_url=current_user.avatar_url,
        role=current_user.role,
        provider=current_user.provider,
    )


@router.get("/{provider}/login")
@limiter.limit("10/minute")  # Max 10 login attempts per minute per IP
async def oauth_login(
    request: Request, provider: str, response: Response, next: Optional[str] = None
):
    """
    Initiate OAuth login flow for any provider.

    Supports: google, facebook, twitter (X)

    Generates authorization URL and sets state cookie for CSRF protection.

    Args:
        provider: OAuth provider name (google, facebook, twitter)

    Returns:
        Redirect to provider's authorization page.

    Raises:
        HTTPException 400: If provider is unknown
        HTTPException 503: If provider is not configured
    """
    try:
        oauth_provider = get_provider(provider)
    except ValueError:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Unsupported OAuth provider: {provider}",
        )

    if not oauth_provider.validate_config():
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=t("errors.oauth_not_configured", provider=provider),
        )

    # Generate state and nonce for CSRF protection (with PKCE for Twitter)
    use_pkce = provider.lower() == "twitter"
    oauth_state = OAuthState.generate(use_pkce=use_pkce)
    if next:
        if not _is_allowed_redirect_uri(next):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Invalid redirect URI",
            )
        oauth_state.redirect_uri = next

    # Encode all state into a signed JWT passed as the OAuth `state` parameter.
    # No cookie is needed — the JWT is returned unchanged by Google in the callback.
    # This avoids iOS Safari ITP cookie issues entirely.
    state_jwt = create_oauth_state_token(oauth_state)

    # Build authorization URL (pass JWT as state instead of bare random token)
    if use_pkce and oauth_state.code_verifier:
        code_challenge = oauth_state.get_code_challenge()
        auth_url = oauth_provider.get_auth_url(
            state_jwt, oauth_state.nonce, code_challenge=code_challenge
        )
    else:
        auth_url = oauth_provider.get_auth_url(state_jwt, oauth_state.nonce)

    resp = RedirectResponse(url=auth_url)
    resp.set_cookie(
        key="oauth_state_nonce",
        value=oauth_state.nonce,
        max_age=600,
        httponly=True,
        samesite="lax",
        secure=settings.cookie_secure,
        path="/api/auth",
    )
    return resp


@router.get("/{provider}/callback")
@limiter.limit("20/minute")  # Allow more callbacks but still rate limit
async def oauth_callback(
    provider: str,
    request: Request,
    code: Optional[str] = None,
    state: Optional[str] = None,
    error: Optional[str] = None,
    session: AsyncSession = Depends(get_session),
):
    """
    Handle OAuth callback for any provider.

    Supports: google, facebook, twitter (X)

    Exchanges code for tokens, creates/updates user, and returns
    an HTML page that posts the access token to the opener window.

    Args:
        provider: OAuth provider name (google, facebook, twitter)

    Returns:
        HTML response with embedded JavaScript for popup communication
    """
    # Get provider instance
    try:
        oauth_provider = get_provider(provider)
    except ValueError:
        return _error_response(f"Unsupported OAuth provider: {provider}")

    # Handle OAuth errors
    if error:
        logger.warning(f"OAuth error from {provider}: {error}")
        err_state = decode_oauth_state_token(state) if state else None
        return _error_response(
            t("errors.oauth_login_failed", provider=provider, error=error),
            error_code="oauth_login_failed",
            redirect_uri=err_state.redirect_uri if err_state else None,
        )

    if not code or not state:
        return _error_response(
            t("errors.missing_oauth_params"), error_code="oauth_login_failed"
        )

    # Validate state by decoding the signed JWT.
    # The JWT contains state, nonce, code_verifier, and redirect_uri.
    saved_state = decode_oauth_state_token(state)
    if not saved_state:
        return _error_response(
            t("errors.invalid_oauth_state"), error_code="oauth_login_failed"
        )

    # Verify browser-bound cookie nonce when present to prevent Login CSRF,
    # and enforce single-use state consumption in Redis.
    cookie_nonce = (
        request.cookies.get("oauth_state_nonce")
        if hasattr(request, "cookies") and isinstance(request.cookies, dict)
        else None
    )
    if cookie_nonce:
        if not secrets.compare_digest(cookie_nonce, saved_state.nonce):
            return _error_response(
                t("errors.invalid_oauth_state"),
                error_code="oauth_login_failed",
                redirect_uri=saved_state.redirect_uri,
            )
        from app.services.cache_service import cache_service

        state_replay_key = f"oauth_state_used:{saved_state.state}"
        if await cache_service.get(state_replay_key):
            return _error_response(
                t("errors.invalid_oauth_state"),
                error_code="oauth_login_failed",
                redirect_uri=saved_state.redirect_uri,
            )
        await cache_service.set(state_replay_key, True, ttl=600)

    try:
        # Exchange code for tokens (with PKCE code_verifier for Twitter)
        logger.info(f"Exchanging OAuth code for {provider} tokens...")
        token_response = await oauth_provider.exchange_code_for_tokens(
            code, code_verifier=saved_state.code_verifier
        )
        access_token = token_response.get("access_token")

        if not access_token:
            logger.error(f"No access token in {provider} response: {token_response}")
            return _error_response(
                t("errors.no_access_token"),
                error_code="oauth_login_failed",
                redirect_uri=saved_state.redirect_uri,
            )

        # Get user info from provider
        logger.info(f"Fetching user info from {provider}...")
        user_info = await oauth_provider.get_user_info(access_token)
        logger.info(f"User info retrieved for {provider}")
        normalized_email = (user_info.email or "").strip().lower()

        # Check if email is verified (skip for Twitter/Facebook/Instagram placeholder emails)
        if not user_info.email_verified and not is_placeholder_email(
            normalized_email, provider=provider
        ):
            return _error_response(
                t("errors.email_not_verified"),
                error_code="email_not_verified",
                redirect_uri=saved_state.redirect_uri,
            )

        # Check if user exists with this provider
        user = await get_user_by_provider(session, provider, user_info.provider_id)

        if not user:
            # If email exists under a different provider, link to that account.
            # Verified OAuth emails are treated as proof of identity.
            # Omit `provider` so no provider can link onto any `*.placeholder` email.
            if user_info.email_verified and not is_placeholder_email(normalized_email):
                existing_user = await get_user_by_email(session, normalized_email)
                if existing_user:
                    user = existing_user

        client_ip = request.client.host if request.client else None

        if not user:
            # Read live system_configs before releasing the pooled DB connection
            config_repo = SystemConfigsRepository(session)
            auth_usercheck_enabled_raw = await config_repo.get_value(
                "auth_usercheck_enabled", "true"
            )
            blocked_domains_raw = await config_repo.get_value(
                "auth_blocked_email_domains", ""
            )
            await session.rollback()

            decision = await evaluate_signup_email_domain(
                email=normalized_email,
                provider=provider,
                email_verified=user_info.email_verified,
                auth_usercheck_enabled_raw=auth_usercheck_enabled_raw,
                blocked_domains_raw=blocked_domains_raw,
                client_ip=client_ip,
            )
            if decision.status == "reject_policy":
                return _error_response(
                    t("errors.signup_email_domain_rejected"),
                    error_code="signup_email_domain_rejected",
                    redirect_uri=saved_state.redirect_uri,
                )
            if decision.status == "reject_unavailable":
                return _error_response(
                    t("errors.signup_verification_unavailable"),
                    error_code="signup_verification_unavailable",
                    redirect_uri=saved_state.redirect_uri,
                )

            # Determine role based on admin emails
            role = (
                UserRole.ADMIN if is_admin_email(normalized_email) else UserRole.READER
            )

            # Create new user
            user = await create_user(
                session=session,
                email=normalized_email,
                display_name=user_info.name,
                provider=provider,
                provider_id=user_info.provider_id,
                role=role,
                avatar_url=user_info.picture,
                last_login_ip=client_ip,
            )
            logger.info(f"Created new user from {provider} OAuth: {user.id}")
        else:
            # Update last login and avatar
            await update_user_login(session, user.id, user_info.picture, client_ip)
            logger.info(
                f"User logged in via {provider} OAuth: {user.id} from {client_ip}"
            )

        # Check if user is active
        if not user.is_active:
            return _error_response(
                t("errors.account_disabled"),
                error_code="account_disabled",
                redirect_uri=saved_state.redirect_uri,
            )

        # Generate tokens
        access_token = create_access_token(user)
        refresh_token, jti = create_refresh_token(user)

        # Store refresh token
        user_agent = request.headers.get("User-Agent", "unknown")
        await store_refresh_token(
            session, user.id, jti, refresh_token, user_agent[:200]
        )

        # Commit changes
        await session.commit()

        # Mobile/CLI redirect flow: redirect back to app with token in fragment
        if saved_state.redirect_uri:
            if _is_allowed_redirect_uri(saved_state.redirect_uri):
                fragment_params = {"access_token": access_token}
                if _is_loopback_redirect_uri(saved_state.redirect_uri):
                    fragment_params["refresh_token"] = refresh_token
                # Use fragment (#) so the token is never sent to the server or logged
                callback_url = (
                    f"{saved_state.redirect_uri}#{urlencode(fragment_params)}"
                )
                redirect_response = RedirectResponse(url=callback_url)
                redirect_response.set_cookie(
                    key=REFRESH_TOKEN_COOKIE,
                    value=refresh_token,
                    max_age=settings.jwt_refresh_token_expire_days * 24 * 60 * 60,
                    httponly=True,
                    secure=settings.cookie_secure,
                    samesite="lax",
                    path="/",
                )
                redirect_response.delete_cookie(OAUTH_STATE_COOKIE, path="/")
                return redirect_response

        # Popup flow: return HTML that posts token to opener
        return _success_response(access_token, refresh_token)

    except Exception as e:
        # Log detailed error for debugging but don't expose to user
        logger.exception(f"OAuth callback error for {provider}: {e}")
        # Return generic error message to prevent information leakage
        return _error_response(
            t("errors.oauth_login_failed"),
            error_code="oauth_login_failed",
            redirect_uri=saved_state.redirect_uri,
        )


@router.post("/refresh")
@limiter.limit("30/minute")  # Allow 30 refresh attempts per minute
async def refresh_access_token(
    request: Request,
    refresh_token: Optional[str] = Cookie(None, alias=REFRESH_TOKEN_COOKIE),
    body: Optional[RefreshTokenRequest] = Body(default=None),
    session: AsyncSession = Depends(get_session),
):
    """
    Refresh an access token using a valid refresh token (from HttpOnly cookie or JSON body).
    """
    resolved_refresh_token = refresh_token or (
        body.refresh_token if body is not None else None
    )
    if not resolved_refresh_token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=t("errors.refresh_token_required"),
        )

    try:
        # Decode refresh token
        payload = decode_jwt(resolved_refresh_token, expected_type="refresh")
        jti = payload.get("jti")
        user_id = payload.get("sub")

        if not jti or not user_id:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail=t("errors.invalid_refresh_token"),
            )

        # Validate token is not revoked
        validated_user_id = await validate_refresh_token(
            session, jti, resolved_refresh_token
        )
        if not validated_user_id or validated_user_id != user_id:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail=t("errors.refresh_token_revoked"),
            )

        # Get fresh user data
        from app.services.user_service import get_user_by_id

        user = await get_user_by_id(session, user_id)

        if not user or not user.is_active:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail=t("errors.user_not_found_inactive"),
            )

        # Generate new access token
        new_access_token = create_access_token(user)

        return {"access_token": new_access_token, "token_type": "bearer"}

    except TokenExpiredError:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=t("errors.refresh_token_expired"),
        )
    except TokenInvalidError as e:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=str(e),
        )


@router.post("/logout")
async def logout(
    response: Response,
    request: Request,
    current_user: User = Depends(get_current_user),
    refresh_token: Optional[str] = Cookie(None, alias=REFRESH_TOKEN_COOKIE),
    body: Optional[RefreshTokenRequest] = Body(default=None),
    session: AsyncSession = Depends(get_session),
):
    """
    Logout the current user (supports refresh token via HttpOnly cookie or JSON body).
    """
    resolved_refresh_token = refresh_token or (
        body.refresh_token if body is not None else None
    )
    if resolved_refresh_token:
        try:
            payload = decode_jwt(resolved_refresh_token, expected_type="refresh")
            jti = payload.get("jti")
            if jti:
                await revoke_refresh_token(session, jti)
                await session.commit()
        except (TokenExpiredError, TokenInvalidError):
            # Token invalid, but still clear cookies
            pass

    # Clear cookies
    response.delete_cookie(REFRESH_TOKEN_COOKIE, path="/")
    response.delete_cookie(OAUTH_STATE_COOKIE, path="/")

    return {"message": t("messages.logged_out")}


class GoogleMobileTokenRequest(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    id_token: str = Field(..., alias="idToken", min_length=16)


class AppleMobileTokenRequest(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    identity_token: str = Field(..., alias="identityToken", min_length=16)
    display_name: Optional[str] = Field(default=None, alias="displayName")


async def _issue_mobile_tokens_for_identity(
    *,
    identity: VerifiedMobileIdentity,
    request: Request,
    session: AsyncSession,
) -> dict:
    normalized_email = (identity.email or "").strip().lower()
    if not identity.email_verified and not is_placeholder_email(
        normalized_email, provider=identity.provider
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=t("errors.email_not_verified"),
        )

    user = await get_user_by_provider(session, identity.provider, identity.provider_id)
    if (
        not user
        and identity.email_verified
        and not is_placeholder_email(normalized_email)
    ):
        existing_user = await get_user_by_email(session, normalized_email)
        if existing_user:
            user = existing_user

    client_ip = request.client.host if request.client else None

    if not user:
        config_repo = SystemConfigsRepository(session)
        auth_usercheck_enabled_raw = await config_repo.get_value(
            "auth_usercheck_enabled", "true"
        )
        blocked_domains_raw = await config_repo.get_value(
            "auth_blocked_email_domains", ""
        )
        await session.rollback()

        decision = await evaluate_signup_email_domain(
            email=normalized_email,
            provider=identity.provider,
            email_verified=identity.email_verified,
            auth_usercheck_enabled_raw=auth_usercheck_enabled_raw,
            blocked_domains_raw=blocked_domains_raw,
            client_ip=client_ip,
        )
        if decision.status == "reject_policy":
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=t("errors.signup_email_domain_rejected"),
            )
        if decision.status == "reject_unavailable":
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail=t("errors.signup_verification_unavailable"),
            )

        role = UserRole.ADMIN if is_admin_email(normalized_email) else UserRole.READER
        user = await create_user(
            session=session,
            email=normalized_email,
            display_name=identity.name,
            provider=identity.provider,
            provider_id=identity.provider_id,
            role=role,
            avatar_url=identity.picture,
            last_login_ip=client_ip,
        )
    else:
        await update_user_login(session, user.id, identity.picture, client_ip)

    if not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=t("errors.account_disabled"),
        )

    access_token = create_access_token(user)
    refresh_token, jti = create_refresh_token(user)
    user_agent = request.headers.get("User-Agent", "ios-app")
    await store_refresh_token(session, user.id, jti, refresh_token, user_agent[:200])
    await session.commit()

    return {
        "access_token": access_token,
        "refresh_token": refresh_token,
        "token_type": "bearer",
    }


@router.post("/google/token")
@limiter.limit("20/minute")
async def exchange_google_mobile_token(
    request: Request,
    payload: GoogleMobileTokenRequest,
    session: AsyncSession = Depends(get_session),
):
    """Exchange a native Google iOS SDK id_token for Kitabim access + refresh tokens."""
    try:
        identity = await verify_google_id_token(payload.id_token)
    except RuntimeError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)
        )
    except MobileTokenVerificationError as exc:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail=str(exc))

    return await _issue_mobile_tokens_for_identity(
        identity=identity, request=request, session=session
    )


@router.post("/apple/token")
@limiter.limit("20/minute")
async def exchange_apple_mobile_token(
    request: Request,
    payload: AppleMobileTokenRequest,
    session: AsyncSession = Depends(get_session),
):
    """Exchange an Apple Sign-In identityToken for Kitabim access + refresh tokens."""
    try:
        identity = await verify_apple_identity_token(
            payload.identity_token, display_name_hint=payload.display_name
        )
    except RuntimeError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)
        )
    except MobileTokenVerificationError as exc:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail=str(exc))

    return await _issue_mobile_tokens_for_identity(
        identity=identity, request=request, session=session
    )


@router.get("/health")
async def auth_health():
    """
    Health check endpoint for auth service.

    Returns:
        dict: Status with list of configured OAuth providers.
    """
    available_providers = get_available_providers()

    return {
        "status": "ok",
        "service": "auth",
        "oauth_providers": available_providers,
        "google_oauth": "google" in available_providers,
        "facebook_oauth": "facebook" in available_providers,
        "twitter_oauth": "twitter" in available_providers,
        "instagram_oauth": "instagram" in available_providers,
    }


def _success_response(access_token: str, refresh_token: str) -> HTMLResponse:
    """
    Generate HTML response for successful OAuth that posts token to opener.
    """
    # Get allowed origins for secure postMessage (no wildcards)
    allowed_origins_list = [
        origin.strip() for origin in settings.cors_origins.split(",") if origin.strip()
    ]
    allowed_origins_json = json.dumps(allowed_origins_list)

    html_content = f"""
    <!DOCTYPE html>
    <html>
    <head>
        <title>Login Successful</title>
        <style>
            body {{
                font-family: system-ui, -apple-system, sans-serif;
                display: flex;
                justify-content: center;
                align-items: center;
                min-height: 100vh;
                margin: 0;
                background: linear-gradient(135deg, #667eea 0%, #764ba2 100%);
                color: white;
            }}
            .container {{
                text-align: center;
                padding: 2rem;
            }}
            .spinner {{
                border: 4px solid rgba(255,255,255,0.3);
                border-top: 4px solid white;
                border-radius: 50%;
                width: 40px;
                height: 40px;
                animation: spin 1s linear infinite;
                margin: 1rem auto;
            }}
            @keyframes spin {{
                0% {{ transform: rotate(0deg); }}
                100% {{ transform: rotate(360deg); }}
            }}
        </style>
    </head>
    <body>
        <div class="container">
            <div class="spinner"></div>
            <h2>Login Successful!</h2>
            <p>Redirecting...</p>
        </div>
        <script>
            const accessToken = "{access_token}";
            const allowedOrigins = {allowed_origins_json};

            // BroadcastChannel used only as a last-resort fallback when no opener exists,
            // so it never leaks the token to unrelated same-origin tabs during popup flow.
            const authChannel = new BroadcastChannel('kitabim_auth');

            function notifyAndClose() {{
                console.log('[Kitabim Auth] Attempting to notify opener...');

                // Try to post to opener (popup flow)
                if (window.opener && !window.opener.closed) {{
                    try {{
                        // Get opener's origin securely
                        const openerOrigin = window.opener.location.origin;

                        console.log('[Kitabim Auth] Opener origin:', openerOrigin);
                        console.log('[Kitabim Auth] Allowed origins:', allowedOrigins);

                        // Post message to opener using verified origin (no wildcard)
                        window.opener.postMessage({{
                            type: 'OAUTH_SUCCESS',
                            accessToken: accessToken
                        }}, openerOrigin);

                        console.log('[Kitabim Auth] Message posted to opener origin, closing in 1000ms...');
                        setTimeout(() => window.close(), 1000);
                        return true;
                    }} catch (err) {{
                        console.error('[Kitabim Auth] Failed to access opener.location (cross-origin):', err);
                        // Cross-origin error - try posting to all allowed origins
                        console.log('[Kitabim Auth] Attempting broadcast to all allowed origins due to cross-origin error...');
                        try {{
                            for (const origin of allowedOrigins) {{
                                window.opener.postMessage({{
                                    type: 'OAUTH_SUCCESS',
                                    accessToken: accessToken
                                }}, origin);
                                console.log('[Kitabim Auth] Posted to:', origin);
                            }}
                            console.log('[Kitabim Auth] Broadcast complete, closing in 1000ms...');
                            setTimeout(() => window.close(), 1000);
                            return true;
                        }} catch (e) {{
                            console.error('[Kitabim Auth] Broadcast failed:', e);
                        }}
                    }}
                }}
                console.log('[Kitabim Auth] No opener window found or opener is closed');
                return false;
            }}

            // Run immediately
            let notified = notifyAndClose();

            // Also try periodically in case opener wasn't ready initially
            let attempts = 0;
            const maxAttempts = 5;
            const interval = setInterval(() => {{
                attempts++;
                if (notifyAndClose()) {{
                    notified = true;
                    clearInterval(interval);
                }} else if (attempts >= maxAttempts) {{
                    clearInterval(interval);

                    // After all attempts, if still no opener, handle the fallback
                    if (!notified) {{
                        console.log('[Kitabim Auth] Opener not found after retries, using BroadcastChannel fallback');
                        // BroadcastChannel fallback — only fires when there is genuinely no popup
                        // opener (i.e. browser-redirect flow, not popup flow).
                        try {{ authChannel.postMessage({{ type: 'OAUTH_SUCCESS', accessToken: accessToken }}); }} catch (_) {{}}

                        // Store token in sessionStorage (clears when tab closes, not persisted).
                        // useAuth reads and clears it immediately on load via recoverSessionToken().
                        // window.close() is blocked by Safari when not opened via window.open(),
                        // so we navigate back to the app root instead.
                        sessionStorage.setItem('kitabim_access_token_session', accessToken);

                        // Update UI while redirecting
                        const container = document.querySelector('.container');
                        const p = container.querySelector('p');
                        const h2 = container.querySelector('h2');

                        h2.textContent = 'Login Successful!';
                        p.textContent = 'Redirecting you back to the app\u2026';

                        // Redirect — useAuth will pick up the token from localStorage on load
                        setTimeout(() => window.location.replace('/'), 800);

                        // Fallback button in case redirect is blocked
                        const btn = document.createElement('button');
                        btn.textContent = 'Continue to App';
                        btn.style.cssText = 'margin-top: 1.5rem; padding: 0.75rem 2rem; background: white; color: #667eea; border: none; border-radius: 12px; cursor: pointer; font-weight: bold; font-size: 1rem; box-shadow: 0 4px 12px rgba(0,0,0,0.1);';
                        btn.onclick = () => window.location.replace('/');
                        container.appendChild(btn);
                    }}
                }}
            }}, 500);
        </script>
    </body>
    </html>
    """

    response = HTMLResponse(content=html_content)

    # Set refresh token as httpOnly cookie
    response.set_cookie(
        key=REFRESH_TOKEN_COOKIE,
        value=refresh_token,
        max_age=settings.jwt_refresh_token_expire_days * 24 * 60 * 60,
        httponly=True,
        secure=settings.cookie_secure,
        samesite="lax",
        path="/",
    )

    # Clear the OAuth state cookie
    response.delete_cookie(OAUTH_STATE_COOKIE, path="/")

    return response


def _build_error_redirect_url(
    redirect_uri: Optional[str], error_code: str
) -> Optional[str]:
    """Append `?auth_error=<error_code>` to a validated OAuth `redirect_uri`."""
    if not redirect_uri or not _is_allowed_redirect_uri(redirect_uri):
        return None
    parts = urlsplit(redirect_uri)
    query_pairs = [
        (k, v)
        for (k, v) in parse_qsl(parts.query, keep_blank_values=True)
        if k != "auth_error"
    ]
    query_pairs.append(("auth_error", error_code))
    return urlunsplit(
        (
            parts.scheme,
            parts.netloc,
            parts.path,
            urlencode(query_pairs),
            parts.fragment,
        )
    )


def _error_response(
    message: str,
    error_code: str = "oauth_login_failed",
    redirect_uri: Optional[str] = None,
) -> HTMLResponse:
    """
    Generate HTML response for OAuth errors across desktop popups and mobile redirects.
    """
    allowed_origins_list = [
        origin.strip() for origin in settings.cors_origins.split(",") if origin.strip()
    ]
    allowed_origins_json = json.dumps(allowed_origins_list)
    safe_redirect_url = _build_error_redirect_url(redirect_uri, error_code)
    redirect_url_json = json.dumps(safe_redirect_url)
    _safe_message = html_module.escape(message)
    button_label = "Return to App" if safe_redirect_url else "Close"
    html_content = f"""
    <!DOCTYPE html>
    <html>
    <head>
        <title>Login Failed</title>
        <style>
            body {{
                font-family: system-ui, -apple-system, sans-serif;
                display: flex;
                justify-content: center;
                align-items: center;
                min-height: 100vh;
                margin: 0;
                background: linear-gradient(135deg, #f5576c 0%, #f093fb 100%);
                color: white;
            }}
            .container {{
                text-align: center;
                padding: 2rem;
                max-width: 400px;
            }}
            .error-icon {{
                font-size: 48px;
                margin-bottom: 1rem;
            }}
            .message {{
                background: rgba(255,255,255,0.2);
                padding: 1rem;
                border-radius: 8px;
                margin: 1rem 0;
            }}
            button {{
                background: white;
                color: #f5576c;
                border: none;
                padding: 12px 24px;
                border-radius: 6px;
                cursor: pointer;
                font-size: 16px;
                font-weight: bold;
                margin-top: 1rem;
            }}
            button:hover {{
                opacity: 0.9;
            }}
        </style>
    </head>
    <body>
        <div class="container">
            <div class="error-icon">⚠️</div>
            <h2>Login Failed</h2>
            <div class="message">{_safe_message}</div>
            <button id="auth-error-action">{button_label}</button>
        </div>
        <script>
            (function() {{
                const payload = {{
                    type: 'OAUTH_ERROR',
                    error: {json.dumps(message)},
                    errorCode: {json.dumps(error_code)}
                }};
                const redirectUrl = {redirect_url_json};
                const allowedOrigins = {allowed_origins_json};

                try {{
                    const authChannel = new BroadcastChannel('kitabim_auth');
                    authChannel.postMessage(payload);
                    authChannel.close();
                }} catch (_) {{}}

                if (window.opener && !window.opener.closed) {{
                    try {{
                        for (const origin of allowedOrigins) {{
                            window.opener.postMessage(payload, origin);
                        }}
                        setTimeout(() => window.close(), 1500);
                    }} catch (err) {{
                        console.error('Failed to post error message:', err);
                    }}
                }} else if (redirectUrl) {{
                    setTimeout(() => window.location.replace(redirectUrl), 1200);
                }} else {{
                    setTimeout(() => {{
                        try {{ window.close(); }} catch (_) {{}}
                    }}, 1200);
                }}

                const btn = document.getElementById('auth-error-action');
                if (btn) {{
                    btn.onclick = function() {{
                        if (redirectUrl) {{
                            window.location.replace(redirectUrl);
                            return;
                        }}
                        try {{ window.close(); }} catch (_) {{}}
                        setTimeout(() => {{
                            if (!window.closed) {{
                                window.location.replace('/');
                            }}
                        }}, 150);
                    }};
                }}
            }})();
        </script>
    </body>
    </html>
    """

    return HTMLResponse(
        content=html_content,
        status_code=400,
        headers={
            # "Cross-Origin-Opener-Policy": "same-origin-allow-popups"
        },
    )
