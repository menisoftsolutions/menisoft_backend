"""Client portal sign-in: its own token types, so a staff token never opens the portal and a client
token never opens the dashboard."""

from ninja.security import HttpBearer
from ninja_jwt.exceptions import TokenError
from ninja_jwt.tokens import AccessToken, RefreshToken

from clients.models import ClientContact

CLAIM = 'contact_id'


class ClientAccessToken(AccessToken):
    token_type = 'client_access'


class ClientRefreshToken(RefreshToken):
    token_type = 'client_refresh'
    access_token_class = ClientAccessToken

    @classmethod
    def for_contact(cls, contact):
        # not for_user: that records the token against a staff account
        token = cls()
        token[CLAIM] = contact.pk
        return token


def signed_in_contact(contact_id):
    """The contact, while they may still sign in."""
    contact = ClientContact.objects.select_related('client').filter(pk=contact_id).first()
    return contact if contact and contact.may_sign_in else None


class ClientAuth(HttpBearer):
    """A signed-in client contact; switching their login off ends it at once."""

    def authenticate(self, request, token):
        try:
            contact_id = ClientAccessToken(token)[CLAIM]
        except (TokenError, KeyError):
            return None
        return signed_in_contact(contact_id)


def tokens_for(contact):
    refresh = ClientRefreshToken.for_contact(contact)
    return {'access_token': str(refresh.access_token), 'refresh_token': str(refresh)}


def rotate(raw_refresh):
    """A new pair for a refresh token, which stops working; None when it cannot be used."""
    try:
        old = ClientRefreshToken(raw_refresh)
        contact = signed_in_contact(old[CLAIM])
        if contact is None:
            return None
        old.blacklist()
    except (TokenError, KeyError):
        return None
    return tokens_for(contact)


def end(raw_refresh):
    try:
        ClientRefreshToken(raw_refresh).blacklist()
    except TokenError:
        pass
