from django.db import models

# App layout convention:
#   models.py   - Django models
#   schemas.py  - Ninja Schema classes (request/response bodies)
#   views.py    - ninja.Router with the app's endpoints
#   admin.py    - Django admin registrations
# New apps live at the repo root and are added to INSTALLED_APPS,
# then their router is mounted in menisoft_backend/api.py.
