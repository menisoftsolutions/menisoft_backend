from django.contrib.auth.models import update_last_login
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError as DjangoValidationError
from ninja import Router
from ninja_jwt.authentication import JWTAuth
from ninja_jwt.exceptions import TokenError
from ninja_jwt.tokens import RefreshToken

from accounts.models import User, normalize_phone
from accounts.schemas import (
    ChangeMyPasswordIn,
    LoginIn,
    LoginOut,
    LogoutIn,
    MeResponse,
    MessageOut,
    RefreshIn,
    RefreshOut,
)
from core.responses import error, success

router = Router(tags=["Auth"])

INVALID_LOGIN = "Invalid email/phone number or password."


def _tokens(user):
    refresh = RefreshToken.for_user(user)
    return {"access_token": str(refresh.access_token), "refresh_token": str(refresh)}


def _find_user(email_or_phone):
    """An email address has an @; anything else is read as a phone number."""
    value = email_or_phone.strip()
    if "@" in value:
        return User.objects.filter(email__iexact=value).first()

    phone = normalize_phone(value)
    if not phone:
        # never match the accounts that have no phone number
        return None
    return User.objects.filter(phone_number=phone).first()


@router.post("/login", response={200: LoginOut, 401: LoginOut, 403: LoginOut}, auth=None)
def login(request, payload: LoginIn):
    user = _find_user(payload.email_or_phone)

    if user is None:
        # Hash anyway so an unknown email or phone number is not measurably
        # faster than a wrong password.
        User().set_password(payload.password)
        return 401, error(INVALID_LOGIN)

    if not user.check_password(payload.password):
        return 401, error(INVALID_LOGIN)

    if not user.is_active:
        return 403, error("This account has been deactivated.")

    tokens = _tokens(user)
    update_last_login(None, user)

    return 200, success("Login successful.", tokens)


@router.post("/refresh", response={200: RefreshOut, 401: RefreshOut}, auth=None)
def refresh(request, payload: RefreshIn):
    try:
        token = RefreshToken(payload.refresh_token)
    except TokenError:
        return 401, error("Invalid or expired token.")

    # A deactivated account must not be able to keep minting access tokens.
    user = User.objects.filter(pk=token.payload.get("user_id")).first()
    if user is None or not user.is_active:
        return 401, error("Invalid or expired token.")

    # A new refresh token every time, so a sign-in lasts 30 days from the last
    # visit rather than from the login. The old one is blacklisted, or signing
    # out would only kill the newest token and every earlier one would still
    # work.
    tokens = _tokens(user)
    token.blacklist()

    return 200, success("Token refreshed.", tokens)


@router.post("/logout", response={200: MessageOut, 401: MessageOut}, auth=None)
def logout(request, payload: LogoutIn):
    # Blacklists the refresh token; the access token lives out its lifetime.
    try:
        RefreshToken(payload.refresh_token).blacklist()
    except TokenError:
        return 401, error("Invalid or expired token.")

    return 200, success("Logged out.")


@router.get("/me", response={200: MeResponse}, auth=JWTAuth())
def me(request):
    return 200, success("Profile fetched.", request.auth)


@router.post(
    "/change-password",
    response={200: MessageOut, 400: MessageOut, 422: MessageOut},
    auth=JWTAuth(),
)
def change_my_password(request, payload: ChangeMyPasswordIn):
    user = request.auth

    if not user.check_password(payload.current_password):
        return 400, error("Your current password is incorrect.")

    if payload.new_password != payload.confirm_password:
        return 400, error("Passwords do not match.")

    if payload.new_password == payload.current_password:
        return 400, error("The new password must be different.")

    try:
        validate_password(payload.new_password, user)
    except DjangoValidationError as exc:
        return 422, error(" ".join(exc.messages))

    user.set_password(payload.new_password)
    user.save(update_fields=['password', 'updated_at'])

    return 200, success("Password updated.")
