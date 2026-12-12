from ninja import Router

router = Router(tags=["Core"])


def _error(message):
    return {"success": False, "message": message, "data": None}


def _success(message, data=None):
    return {"success": True, "message": message, "data": data}


@router.get("/health", response={200: dict})
def health(request):
    """Health check endpoint; also demonstrates the response envelope."""
    return 200, _success("OK", {"status": "healthy"})
