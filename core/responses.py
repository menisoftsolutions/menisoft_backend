"""The response envelope every endpoint returns.

    {"success": bool, "message": str, "data": ... | null}

Kept here rather than in a views module so any app can import it. The admin
panel reads this shape on every response (src/types/api.types.ts), errors
included, so error responses must wear it too.
"""


def success(message, data=None):
    return {'success': True, 'message': message, 'data': data}


def error(message, data=None):
    return {'success': False, 'message': message, 'data': data}
