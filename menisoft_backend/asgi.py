"""
ASGI config for Menisoft Backend project.

It exposes the ASGI callable as a module-level variable named ``application``.

For more information on this file, see
https://docs.djangoproject.com/en/4.2/howto/deployment/asgi/
"""

import os

from django.core.asgi import get_asgi_application

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'menisoft_backend.settings')

# sets Django up before the socket routes import their models
django_application = get_asgi_application()

from channels.routing import ProtocolTypeRouter, URLRouter  # noqa: E402

from notifications.routing import websocket_urlpatterns  # noqa: E402

# HTTP goes through Django; websockets carry the admin's notification bell
application = ProtocolTypeRouter({
    'http': django_application,
    'websocket': URLRouter(websocket_urlpatterns),
})

# the face models load while the server starts, not at the first staff photo or check-in
from attendance.faces import warm_up_in_background  # noqa: E402

warm_up_in_background()
