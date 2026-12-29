"""Offline, single-worker image analysis. No image or template storage here.

Only the optional inference process needs OpenCV. Load networks from the
verified bytes themselves, never a pathname supplied by the client.
"""
import hashlib
from pathlib import Path

import numpy as np


YOLO = 'yolox_nano.onnx'
YUNET = 'face_detection_yunet_2023mar.onnx'
SFACE = 'face_recognition_sface_2021dec.onnx'
_ZOO = ('https://media.githubusercontent.com/media/opencv/opencv_zoo/'
        '48b10fa505aeb51fbd127fc60a5c660040e823b7/models/')
MODELS = {
    YOLO: ('https://github.com/Megvii-BaseDetection/YOLOX/releases/download/0.1.1rc0/' + YOLO,
           3659407, 'c789161ed43c8269fcd4e67c67eeeb4e80c622da2eb296a20bc6007bd18a0b7d'),
    YUNET: (_ZOO + 'face_detection_yunet/' + YUNET,
            232589, '8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4'),
    SFACE: (_ZOO + 'face_recognition_sface/' + SFACE,
            38696353, '0ba9fbfa01b5270c96627c4ef784da859931e02f04419c829e83484087c34e79'),
}

# Subset of the network's COCO classes. Never relabel a bag as a parcel.
LABELS = {
    0: 'person', 1: 'bicycle', 2: 'car', 3: 'motorcycle', 5: 'bus', 7: 'truck',
    14: 'bird', 15: 'cat', 16: 'dog', 17: 'horse', 18: 'sheep', 19: 'cow',
    21: 'bear', 24: 'backpack', 25: 'umbrella', 26: 'handbag', 28: 'suitcase',
}
MAX_JPEG = 4 * 1024 * 1024
_SIDE = 416
_THRESHOLD = 0.40


def smeared(gray, *, thumbnail=False):
    return smear_start(gray, thumbnail=thumbnail) is not None


def smear_start(gray, *, thumbnail=False):
    """Look for a lost slice that repeats a textured line down to the bottom.

    Return the first suspect row or None. Motion detection can still
    use the rows above the damage. Pictures used as evidence cannot.
    """
    pixels = gray.astype(np.int16, copy=False)
    vertical = np.abs(np.diff(pixels, axis=0))
    varied = np.flatnonzero((vertical > 3).mean(axis=1) > .045)
    if not len(varied):
        return None
    start = int(varied[-1]) + 1
    row = pixels[-1]
    contrast = np.abs(np.diff(row))
    if np.count_nonzero(contrast > 5) < 12:
        return None
    repeated = (start >= 3 and len(pixels) - start >= (3 if thumbnail else 6)
                and np.count_nonzero(np.ptp(pixels[start:], axis=0) > 6) <= 8
                and np.mean(vertical[max(0, start-10):start] > 4) >= .08)
    if not repeated and thumbnail and len(vertical) >= 13:
        # A JPEG block can span the transition and leave small differences
        # between repeated rows. Require a sharp drop in vertical detail and
        # strong horizontal texture, even after allowing for compression.
        noise = vertical[-3:].mean()
        above = vertical[-13:-3].mean()
        repeated = noise <= 3.5 and noise < above * .28 and contrast.mean() > 5 * noise
        start = min(start, len(pixels) - 4)
    if not repeated:
        return None
    # A fence or grille can repeat the same pattern in both directions.
    # Only check horizontal periodicity for suspected damage.
    if any(np.mean(np.abs(row[step:] - row[:-step])) <= 1.5
           for step in range(2, min(25, len(row) // 2))):
        return None
    return start


def jpeg_size(data):
    """Reject oversized frames before OpenCV allocates pixels. Return (w, h)."""
    if (not isinstance(data, bytes) or not 12 <= len(data) <= MAX_JPEG
            or not data.startswith(b'\xff\xd8') or not data.endswith(b'\xff\xd9')):
        raise ValueError('invalid')
    start = 2
    size = None
    for _ in range(512):
        if start + 4 > len(data) or data[start] != 255:
            break
        marker = data[start + 1]
        start += 2
        length = int.from_bytes(data[start:start+2], 'big')
        if length < 2 or start + length > len(data) - 2:
            break
        if marker == 0xda:  # Start of scan
            if size and length >= 8:
                return size
            break
        if marker in (0xc0, 0xc1, 0xc2):  # Sequential or progressive JPEG
            if size or length < 11 or data[start + 2] != 8:
                break
            height = int.from_bytes(data[start+3:start+5], 'big')
            width = int.from_bytes(data[start+5:start+7], 'big')
            channels = data[start+7]
            if (min(width, height) < 16 or max(width, height) > 4096
                    or channels not in (1, 3) or length != 8 + channels * 3):
                break
            size = (width, height)
        elif not (0xe0 <= marker <= 0xef or marker in (0xc4, 0xdb, 0xdd, 0xfe)):
            break
        start += length
    raise ValueError('invalid')


def _weights(directory, name):
    _, length, digest = MODELS[name]
    file = Path(directory) / name
    if file.is_symlink() or not file.is_file() or file.stat().st_size != length:
        raise ValueError('model')
    with file.open('rb') as stream:
        data = stream.read(length + 1)
    if len(data) != length or hashlib.sha256(data).hexdigest() != digest:
        raise ValueError('model')
    return np.frombuffer(data, np.uint8)


def _anchors():
    grids = []
    for stride in (8, 16, 32):
        n = _SIDE // stride
        y, x = np.indices((n, n))
        grids.append(np.stack([x, y, np.full_like(x, stride)], axis=-1).reshape(-1, 3))
    return np.concatenate(grids).astype(np.float32)


def _candidates(output, anchors, width, height):
    """Decode anchor-free YOLOX predictions to clipped boxes in source space."""
    if output.shape != (1, len(anchors), 85):
        raise ValueError('model')
    rows = output[0]
    keep = np.flatnonzero((rows[:, 4] >= _THRESHOLD) & np.isfinite(rows).all(axis=1))
    if not keep.size:
        return [], [], []
    rows = rows[keep]
    probabilities = rows[:, 5:]
    ids = probabilities.argmax(axis=1)
    scores = rows[:, 4] * probabilities.max(axis=1)
    chosen = np.flatnonzero((scores >= _THRESHOLD) & np.isin(ids, list(LABELS)))
    # Bound postprocessing even if an image triggers a very large number of boxes.
    chosen = chosen[np.argsort(-scores[chosen])[:256]]
    anchor = anchors[keep[chosen]]
    stride = anchor[:, 2:] * (max(width, height) / _SIDE)
    center = (rows[chosen, :2] + anchor[:, :2]) * stride
    half = np.exp(np.clip(rows[chosen, 2:4], -12, 6)) * stride / 2
    left = np.clip(center - half, 0, [width, height])
    span = np.clip(center + half, 0, [width, height]) - left
    visible = (span >= 2).all(axis=1)
    boxes = np.concatenate((left, span), axis=1)[visible]
    return boxes.tolist(), scores[chosen][visible].tolist(), ids[chosen][visible].tolist()


def _box(row, width, height):
    return [float(x) / n for x, n in zip(row[:4], (width, height, width, height))]


def _match(vector, templates):
    # Cosine similarity is not a probability. Require a clear winner and
    # abstain on lookalikes, bad descriptors, and low-confidence matches.
    winner, best, second = None, -1., -1.
    for key, values in templates.items():
        try:
            sample = np.asarray(values, dtype=np.float32)
        except (TypeError, ValueError, OverflowError):
            return None
        if sample.shape != (128,) or not 0.999 <= np.linalg.norm(sample) <= 1.001:
            return None
        similarity = float(np.dot(sample, vector))
        if similarity > best:
            winner, best, second = key, similarity, best
        elif similarity > second:
            second = similarity
    if winner is not None and best >= .55 and best - second >= .08:
        return winner, min(1., best)
    return None


def _paint(frame, box, ambient):
    """Veto unreliable colors. This never assigns a color or changes detection."""
    height, width = frame.shape[:2]
    x, y, w, h = box
    # Stay inside the unpadded detection and away from the road and edges.
    left, right = max(0, round((x+.13*w)*width)), min(width, round((x+.87*w)*width))
    top, bottom = max(0, round((y+.22*h)*height)), min(height, round((y+.86*h)*height))
    if min(right-left, bottom-top) < 12 or ambient < 44:
        return 'unknown'
    crop = frame[top:bottom:max(1, (bottom-top)//32), left:right:max(1, (right-left)//48)]
    b, g, r = np.moveaxis(crop.astype(np.int16), -1, 0)
    other = np.maximum(b, g)
    if (other >= 40).mean() < .20 or (np.minimum(b, g) > 236).mean() > .65:
        return 'unknown'
    # Exclude highlights and warm browns/oranges. A lamp, a bright horizontal
    # strip or red reflected on the road is insufficient. Require diffuse
    # color across the middle AND the lower panel, in several rows and columns.
    red = ((r >= 68) & (r < 245) & (r-other > 39) & (5*other < 3*r)
           & (4*(g-b) < r-b+15) & (2*(b-g) < r-g+15))
    if red.mean() < .36:
        return 'lit'
    rows, cols = red.shape
    glare = ((r >= 240) & (r-other > 75)).mean()
    # Reject a strip or two bright spots separated by a neutral panel.
    across = red.mean(axis=1)
    core = red[:, cols//3:2*cols//3]
    middle = core[rows//4:rows*3//5]
    if (glare >= .23 or middle.mean() < .32 or red[rows*2//3:].mean() < .30
            or red[:rows*3//5].mean() < .23 or core.mean() < .24
            or (across > .44).mean() < .36 or (red.mean(axis=0) > .28).mean() < .56):
        return 'lit'
    # Require a second surface away from the usual location of brake
    # lights. In loose detections the last rows can include asphalt. In
    # that case only accept an even upper panel with very little glare.
    if red[-max(2, rows//8):].mean() >= (.46 if glare > .09 else .22):
        return 'red'
    if glare < .08:
        even = (across >= .68) & (r.std(axis=1) <= 35)
        if even.mean() >= .20 and even[:rows//4].mean() >= .50:
            return 'red'
    return 'lit'


class Vision:
    """YOLOX-Nano with optional, explicitly enabled YuNet and SFace."""

    def __init__(self, model_dir, faces=False, *, paint=False):
        import cv2
        self.cv = cv2
        self.paint = paint
        cv2.setNumThreads(1)
        cv2.ocl.setUseOpenCL(False)
        self.net = cv2.dnn.readNetFromONNX(_weights(model_dir, YOLO))
        self.net.setPreferableBackend(cv2.dnn.DNN_BACKEND_OPENCV)
        self.net.setPreferableTarget(cv2.dnn.DNN_TARGET_CPU)
        self.anchors = _anchors()
        self.detector = self.recognizer = None
        if faces:
            empty = np.empty(0, np.uint8)
            self.detector = cv2.FaceDetectorYN.create(
                'onnx', _weights(model_dir, YUNET), empty, (320, 320), .70, .3, 1000)
            self.recognizer = cv2.FaceRecognizerSF.create(
                'onnx', _weights(model_dir, SFACE), empty)

    def _image(self, data):
        width, height = jpeg_size(data)
        cv = self.cv
        try:
            frame = cv.imdecode(np.frombuffer(data, np.uint8),
                                cv.IMREAD_COLOR | cv.IMREAD_IGNORE_ORIENTATION)
        except cv.error:
            raise ValueError('invalid') from None
        if frame is None or frame.shape != (height, width, 3):
            raise ValueError('invalid')
        return frame

    def detect(self, jpeg_bytes):
        return self._objects(self._image(jpeg_bytes))

    def sample(self, jpeg_bytes):
        """Reuse the detector decode for a tiny in-memory motion reference."""
        frame = self._image(jpeg_bytes)
        cv = self.cv
        small = cv.resize(frame, (160, 90), interpolation=cv.INTER_AREA)
        gray = cv.cvtColor(small, cv.COLOR_BGR2GRAY)
        detail = cv.resize(frame, (160, min(180, frame.shape[0])), interpolation=cv.INTER_AREA)
        if smeared(cv.cvtColor(detail, cv.COLOR_BGR2GRAY), thumbnail=True):
            raise ValueError('incomplete picture')
        objects = self._objects(frame)
        if self.paint:
            # One scalar per vehicle, using pixels already decoded for motion.
            ambient = None
            for obj in objects:
                if obj['label'] in ('car', 'bus', 'truck', 'motorcycle', 'bicycle'):
                    if ambient is None:
                        ambient = np.median(small[::3, ::3, 1])
                    obj['_paint'] = _paint(frame, obj['box'], ambient)
        return objects, gray

    def subject_image(self, jpeg_bytes, box):
        """Give the captioner one subject with a little context, never a second view."""
        frame = self._image(jpeg_bytes)
        h, w = frame.shape[:2]
        x, y, dx, dy = box
        # Include what a person may be carrying. Avoid widening a small crop
        # to the whole parking area just to meet a preferred model resolution.
        pad = .25 * max(dx*w, dy*h)
        x0, x1 = max(0, round(x*w-pad)), min(w, round((x+dx)*w+pad))
        y0, y1 = max(0, round(y*h-pad)), min(h, round((y+dy)*h+pad))
        if min(x1-x0, y1-y0) < 8:
            raise ValueError('invalid')
        cv = self.cv
        try:
            ok, encoded = cv.imencode('.jpg', frame[y0:y1, x0:x1], [cv.IMWRITE_JPEG_QUALITY, 90])
        except cv.error:
            raise ValueError('invalid') from None
        if not ok:
            raise ValueError('invalid')
        return encoded.tobytes()

    def _objects(self, frame):
        cv = self.cv
        height, width = frame.shape[:2]
        scale = _SIDE / max(height, width)
        w, h = max(1, int(width * scale)), max(1, int(height * scale))
        # The pinned export expects 0..255 BGR with top-left letterboxing.
        image = np.full((_SIDE, _SIDE, 3), 114, np.uint8)
        image[:h, :w] = cv.resize(frame, (w, h))
        self.net.setInput(cv.dnn.blobFromImage(image))
        boxes, scores, ids = _candidates(self.net.forward(), self.anchors, width, height)
        if not boxes:
            return []
        selected = cv.dnn.NMSBoxesBatched(boxes, scores, ids, _THRESHOLD, .45)
        return [dict(label=LABELS[ids[i]], score=scores[i], box=_box(boxes[i], width, height))
                for i in selected[:24]]

    def _faces(self, jpeg_bytes):
        if self.detector is None:
            raise ValueError('invalid')
        frame = self._image(jpeg_bytes)
        h, w = frame.shape[:2]
        if max(h, w) > 1280:
            scale = 1280 / max(h, w)
            frame = self.cv.resize(frame, (max(1, int(w * scale)), max(1, int(h * scale))),
                                   interpolation=self.cv.INTER_AREA)
            h, w = frame.shape[:2]
        if min(w, h) < 64:
            raise ValueError('quality')
        self.detector.setInputSize((w, h))
        rows = self.detector.detect(frame)[1]
        return frame, [] if rows is None else rows

    def _feature(self, frame, row, enroll):
        cv = self.cv
        height, width = frame.shape[:2]
        x, y, w, h = row[:4]
        left, right, nose = row[4:10].reshape(3, 2)
        eye_span = right[0] - left[0]
        if (not np.isfinite(row).all() or row[-1] < .85 or min(x, y) < 0
                or x + w > width or y + h > height
                or min(w, h) < (64 if enroll else 44)
                or eye_span < (28 if enroll else 18)
                or abs(left[1] - right[1]) > .4 * eye_span
                or abs(nose[0] - (left[0]+right[0]) / 2) > .36 * eye_span):
            raise ValueError('quality')
        crop = self.recognizer.alignCrop(frame, row)
        gray = cv.cvtColor(crop, cv.COLOR_BGR2GRAY)
        if gray.std() < 20 or cv.Laplacian(gray, cv.CV_32F).var() < 35:
            raise ValueError('quality')
        vector = self.recognizer.feature(crop).reshape(-1)
        norm = np.linalg.norm(vector)
        if vector.shape != (128,) or not np.isfinite(norm) or norm < 1e-6:
            raise ValueError('quality')
        return vector / norm

    def enroll(self, jpeg_bytes):
        frame, rows = self._faces(jpeg_bytes)
        if not len(rows):
            raise ValueError('no_face')
        if len(rows) != 1:
            raise ValueError('many_faces')
        return self._feature(frame, rows[0], True).tolist()

    def recognize(self, jpeg_bytes, templates):
        if self.detector is None or not templates:
            return []
        frame, rows = self._faces(jpeg_bytes)
        height, width = frame.shape[:2]
        matches = {}
        for row in rows[:8]:
            try:
                vector = self._feature(frame, row, False)
            except ValueError:
                continue
            match = _match(vector, templates)
            if match:
                key, score = match
                if key not in matches or score > matches[key]['score']:
                    matches[key] = dict(id=key, score=score, box=_box(row, width, height))
        return list(matches.values())
