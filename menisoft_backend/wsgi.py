"""
WSGI config for Menisoft Backend project.

It exposes the WSGI callable as a module-level variable named ``application``.

For more information on this file, see
https://docs.djangoproject.com/en/4.2/howto/deployment/wsgi/
"""

import os

from django.core.wsgi import get_wsgi_application

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'menisoft_backend.settings')

application = get_wsgi_application()

# the face models load while the server starts, not at the first staff photo or check-in
from attendance.faces import warm_up_in_background  # noqa: E402

warm_up_in_background()
