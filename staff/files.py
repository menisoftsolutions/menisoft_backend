"""Checks on uploaded files. What a file is comes from its content, not its name."""

from io import BytesIO

from django.core.files.base import ContentFile
from PIL import Image, ImageOps

MAX_BYTES = 5 * 1024 * 1024
TOO_BIG = 'The file is larger than 5 MB.'
PHOTO_SIZE = (400, 400)
SNAPSHOT_SIZE = (640, 640)
IMAGE_TYPES = {'JPEG': 'image/jpeg', 'PNG': 'image/png', 'WEBP': 'image/webp'}


class BadFile(Exception):
    pass


def make_photo(upload):
    """A square, compressed copy of the uploaded picture."""
    if upload.size > MAX_BYTES:
        raise BadFile(TOO_BIG)
    try:
        with Image.open(upload, formats=list(IMAGE_TYPES)) as image:
            image = ImageOps.exif_transpose(image).convert('RGB')
            image = ImageOps.fit(image, PHOTO_SIZE)
            out = BytesIO()
            image.save(out, 'WEBP', quality=82)
    except Exception:
        raise BadFile('Choose a JPG, PNG or WebP photo.')
    return ContentFile(out.getvalue(), name='photo.webp')


def make_snapshot(upload, size=SNAPSHOT_SIZE):
    """A smaller, compressed copy of a camera picture, keeping its shape."""
    if upload.size > MAX_BYTES:
        raise BadFile(TOO_BIG)
    try:
        with Image.open(upload, formats=list(IMAGE_TYPES)) as image:
            image = ImageOps.exif_transpose(image).convert('RGB')
            image.thumbnail(size)
            out = BytesIO()
            image.save(out, 'WEBP', quality=80)
    except Exception:
        raise BadFile('Send a JPG, PNG or WebP picture.')
    return ContentFile(out.getvalue(), name='photo.webp')


def document_type(upload):
    """The content type of an uploaded document."""
    if upload.size > MAX_BYTES:
        raise BadFile(TOO_BIG)
    start = upload.read(5)
    upload.seek(0)
    if start == b'%PDF-':
        return 'application/pdf'
    try:
        with Image.open(upload, formats=list(IMAGE_TYPES)) as image:
            content_type = IMAGE_TYPES[image.format]
            image.verify()
    except Exception:
        raise BadFile('Choose a PDF, JPG, PNG or WebP file.')
    upload.seek(0)
    return content_type
