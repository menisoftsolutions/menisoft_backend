"""How an endpoint says who may use it: `auth=Allow("branches.view")`."""

from ninja_jwt.authentication import JWTAuth


class Forbidden(Exception):
    def __init__(self, message='You do not have access to this.'):
        self.message = message


class Allow(JWTAuth):
    """Signed in, with any one of these permissions."""

    def __init__(self, *codes):
        super().__init__()
        self.codes = codes

    def authenticate(self, request, token):
        user = super().authenticate(request, token)
        if not any(user.can(code) for code in self.codes):
            raise Forbidden
        return user
