"""Offline geometry and privacy checks, no camera or downloaded model needed."""
import hashlib
from pathlib import Path
import struct
import tempfile
import unittest
from unittest.mock import Mock, patch

import numpy as np

from nvr import ai_vision as vision


def header(width=640, height=360, marker=0xc0):
    # Enough JPEG header to exercise the size check, not a decodable image.
    return (b'\xff\xd8\xff\xe0\x00\x04xx' +
            struct.pack('>BBHBHHB', 255, marker, 11, 8, height, width, 1) +
            b'\x01\x11\x00\xff\xda\x00\x08\x01\x01\x00\x00\x3f\x00\xff\xd9')


class InputTests(unittest.TestCase):
    def test_sequential_and_progressive_headers(self):
        self.assertEqual(vision.jpeg_size(header()), (640, 360))
        self.assertEqual(vision.jpeg_size(header(1080, 1920, 0xc2)), (1080, 1920))

    def test_invalid_headers_rejected_before_pixel_allocation(self):
        for data in [None, b'', b'\x89PNG', header(0), header(65000), header(360, 65535),
                     header(marker=0xc3), header()[:-1], header()[:8]+header()[8:22]*2+header()[22:],
                     header().replace(b'\x00\x04', b'\x00\x01'),
                     header().replace(b'\x00\x04', b'\xff\xff'),
                     header()[:-2] + bytes(vision.MAX_JPEG) + b'\xff\xd9']:
            with self.assertRaisesRegex(ValueError, '^invalid$'):
                vision.Vision.__new__(vision.Vision)._image(data)

    def test_only_verified_model_bytes_are_returned(self):
        item = ('', 5, hashlib.sha256(b'valid').hexdigest())
        with tempfile.TemporaryDirectory() as temp, patch.dict(vision.MODELS, {'sample': item}):
            file = Path(temp) / 'sample'
            for payload in (b'wrong', b'not-right', b''):
                file.write_bytes(payload)
                with self.assertRaisesRegex(ValueError, '^model$'):
                    vision._weights(temp, 'sample')
            file.write_bytes(b'valid')
            weights = vision._weights(temp, 'sample')
            file.write_bytes(b'wrong')
            self.assertEqual(bytes(weights), b'valid')
            self.assertFalse(weights.flags.writeable)


class ObjectTests(unittest.TestCase):
    def test_caption_crop_keeps_subject_but_excludes_distant_parked_vehicle(self):
        v = vision.Vision.__new__(vision.Vision)
        v.cv = Mock()
        v.cv.imencode.return_value = (True, np.array([1,2], dtype=np.uint8))
        scene = np.zeros((100,200,3), dtype=np.uint8)
        scene[10:30, :40] = 80
        scene[20:40, 140:180] = 220
        with patch.object(v, '_image', return_value=scene):
            self.assertEqual(v.subject_image(b'frame', [0,.1,.2,.2]), bytes([1,2]))
            crop = v.cv.imencode.call_args.args[1]
            self.assertEqual(crop.shape, (40,50,3))
            self.assertEqual(crop.max(),80)
            self.assertEqual(scene.max(),220)
            with self.assertRaises(ValueError):
                v.subject_image(b'frame', [0,.1,.002,.001])

    def test_decode_filters_scores_and_clips_edges(self):
        anchors = vision._anchors()
        self.assertEqual(anchors.shape, (3549, 3))
        raw = np.zeros((1, len(anchors), 85), np.float32)
        raw[0, :7, 4:6] = [.8, .9]
        raw[0, 1, 4:6] = [.5, .7]   # .35 joint probability
        raw[0, 2, 0] = np.nan
        raw[0, 3, 0] = -5            # entirely offscreen
        raw[0, 4, 5+60] = .95        # unsupported category beats person
        raw[0, 5, 1] = 31            # entirely in bottom padding
        raw[0, 6, 5+2] = .95         # car
        boxes, scores, ids = vision._candidates(raw, anchors, 832, 416)
        self.assertEqual(ids, [2, 0])
        np.testing.assert_allclose(scores, [.76, .72])
        np.testing.assert_allclose(boxes, [[88, 0, 16, 8], [0, 0, 8, 8]])
        self.assertEqual(vision._box(boxes[1], 832, 416), [0, 0, 8/832, 8/416])

    def test_blank_scene_and_wrong_model(self):
        grid = vision._anchors()
        blank = np.zeros((1, len(grid), 85), dtype=np.float32)
        self.assertEqual(vision._candidates(blank, grid, 640, 360), ([], [], []))
        with self.assertRaisesRegex(ValueError, '^model$'):
            vision._candidates(blank[:, :, :12], grid, 640, 360)
        self.assertNotIn('package', vision.LABELS.values())


class FaceTests(unittest.TestCase):
    def setUp(self):
        self.v = vision.Vision.__new__(vision.Vision)
        self.v.detector = None
        self.v.recognizer = Mock()
        self.q = np.eye(128, dtype=np.float32)[0]
        self.image = np.zeros((320, 320, 3), dtype=np.uint8)

    def test_disabled_or_empty_gallery_skips_analysis(self):
        with self.assertRaisesRegex(ValueError, '^invalid$'):
            self.v.enroll(b'')
        self.assertEqual(self.v.recognize(b'', {'a': self.q}), [])
        self.v.detector = Mock()
        self.assertEqual(self.v.recognize(b'', {}), [])
        self.v.detector.detect.assert_not_called()

    def test_enroll_requires_one_good_face(self):
        self.v.cv = Mock()
        for rows, error in [([], 'no_face'), ([None, None], 'many_faces'),
                            ([np.zeros(15)], 'quality')]:
            with patch.object(self.v, '_faces', return_value=(self.image, rows)):
                with self.assertRaisesRegex(ValueError, '^' + error + '$'):
                    self.v.enroll(b'')
        self.v.recognizer.alignCrop.assert_not_called()

    def test_unknown_ambiguous_and_corrupt_descriptors_abstain(self):
        other = np.roll(self.q, 1)
        self.assertEqual(vision._match(self.q, {'a': self.q.tolist(), 'b': other}), ('a', 1.))
        for gallery in [{}, {'a': other}, {'a': self.q, 'b': self.q},
                        {'a': self.q, 'b': .96*self.q + .28*other},
                        {'a': .5*self.q + np.sqrt(.75)*other},
                        {'a': self.q*2}, {'a': self.q[:127]}, {'a': [np.nan]*128},
                        {'a': self.q, 'b': ['invalid']}]:
            self.assertIsNone(vision._match(self.q, gallery))

    def test_only_recognized_ids_leave_the_worker(self):
        self.v.detector = Mock()
        rows = [np.array([0, 0, 160, 80])] * 4
        with patch.object(self.v, '_faces', return_value=(self.image, rows)), \
                patch.object(self.v, '_feature', side_effect=[
                    ValueError('quality'), self.q, np.roll(self.q, 1), self.q]):
            self.assertEqual(self.v.recognize(b'', {'a': self.q.tolist()}),
                             [dict(id='a', score=1., box=[0., 0., .5, .25])])
