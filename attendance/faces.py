"""Is the face at the camera the face in the staff photo?

DeepFace finds the faces in a picture with RetinaFace and turns each into 512
numbers with ArcFace. Two pictures of the same person give numbers that point the
same way, which cosine similarity measures. Both models' weights are fetched once
into DeepFace's own folder, ~/.deepface/weights (or under $DEEPFACE_HOME), by
`manage.py download_face_models` or else on first use. The server loads both as it
starts (warm_up_in_background), so nobody waits for them at a photo or a check-in.
"""

import functools
import logging
import os
import threading
import time
import warnings
from io import BytesIO
from types import SimpleNamespace

import numpy as np
from django.conf import settings
from PIL import Image, ImageOps

logger = logging.getLogger(__name__)

MODEL = 'ArcFace'
DETECTOR = 'retinaface'
# from this cosine similarity on, two faces are the same person
SAME_PERSON = 0.40
# Bigger pictures are shrunk first. DeepFace pads a picture by half its size on each side
# before RetinaFace looks, so this decides the speed: at 320 px a face near the camera is
# still well over ArcFace's 112 px, and is read in about a quarter of the time of 640 px.
LONGEST_SIDE = 320

# DeepFace keeps one copy of each model for the whole server, so pictures go through one at a time
_one_at_a_time = threading.Lock()


class FaceProblem(Exception):
    """The picture cannot be matched."""


class NoFace(FaceProblem):
    pass


class ManyFaces(FaceProblem):
    def __init__(self, count):
        super().__init__(f'{count} faces')
        self.count = count


class NoModels(Exception):
    """DeepFace or the models' weights are missing and could not be had."""


def _deepface():
    """DeepFace with both models ready: loaded once, as the server starts or else at the first face."""
    # TensorFlow's start-up notes help nobody here
    os.environ.setdefault('TF_CPP_MIN_LOG_LEVEL', '2')
    logging.getLogger('tensorflow').setLevel(logging.ERROR)
    try:
        # DeepFace turns off every Python warning as it loads: keep them for the rest of the server
        with warnings.catch_warnings():
            from deepface import DeepFace
        _no_enlarging()
        # each fetches its weights the first time; DeepFace keeps the models after
        DeepFace.build_model(MODEL)
        DeepFace.build_model(DETECTOR, task='face_detector')
    except Exception as exc:
        raise NoModels(f'The face models are not available: {exc}') from exc
    return DeepFace


def _no_enlarging():
    """RetinaFace first enlarges each picture to 1024 px on its short side, which is most of the
    time a face takes. The faces here are near the camera and big enough as they come, so
    DeepFace's RetinaFace looks at the picture at the size it is given."""
    try:
        from deepface.models.face_detection import RetinaFace as client
        rf = client.rf
        if isinstance(rf, SimpleNamespace):
            return
        client.rf = SimpleNamespace(
            build_model=rf.build_model, detect_faces=functools.partial(rf.detect_faces, allow_upscaling=False))
    except (ImportError, AttributeError):
        # another DeepFace, laid out differently: faces are still read, only slower
        logger.warning('RetinaFace will enlarge pictures: this DeepFace is not the one expected.')


def load_models():
    """Have both models ready, fetching their weights if they are not here yet."""
    with _one_at_a_time:
        _deepface()


def warm_up():
    """Load both models and run them once, so the first photo or check-in is not the slow one."""
    started = time.perf_counter()
    blank = np.zeros((LONGEST_SIDE, LONGEST_SIDE, 3), np.uint8)
    try:
        with _one_at_a_time:
            # no face in it, so DeepFace reads the whole picture: both models run
            _deepface().represent(
                img_path=blank, model_name=MODEL, detector_backend=DETECTOR, enforce_detection=False)
    except Exception:
        logger.warning('The face models could not be loaded ahead; the first face will load them.', exc_info=True)
        return
    logger.info('Face models ready in %.1f s.', time.perf_counter() - started)


def warm_up_in_background():
    """Called as the server starts: TensorFlow takes seconds to load, and requests go on meanwhile."""
    if getattr(settings, 'FACE_WARM_UP', True):
        threading.Thread(target=warm_up, name='face-models', daemon=True).start()


def _picture(data):
    """A picture's bytes as the array DeepFace takes: upright, shrunk if big, colours in BGR order."""
    try:
        with Image.open(BytesIO(data), formats=['JPEG', 'PNG', 'WEBP']) as image:
            image = ImageOps.exif_transpose(image).convert('RGB')
    except Exception as exc:
        raise NoFace('Not a picture.') from exc
    image.thumbnail((LONGEST_SIDE, LONGEST_SIDE))
    return np.ascontiguousarray(np.asarray(image)[:, :, ::-1])


def face_of(data):
    """The numbers of the one face in a picture, given as JPEG, PNG or WebP bytes."""
    image = _picture(data)
    with _one_at_a_time:
        deepface = _deepface()
        try:
            found = deepface.represent(
                img_path=image, model_name=MODEL, detector_backend=DETECTOR, enforce_detection=True)
        except ValueError as exc:
            # how DeepFace says it found no face
            raise NoFace(str(exc)) from exc
    if not found:
        raise NoFace('No face.')
    if len(found) > 1:
        raise ManyFaces(len(found))
    return [round(float(x), 6) for x in found[0]['embedding']]


def similarity(a, b):
    a, b = np.asarray(a, float), np.asarray(b, float)
    return float(a @ b / (np.linalg.norm(a) * np.linalg.norm(b)))


def same_person(a, b):
    return similarity(a, b) >= SAME_PERSON
