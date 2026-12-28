"""Color checks on synthetic body panels. No photos, weights or network."""
import unittest

import numpy as np

from nvr import ai_gemma as gemma, ai_worker, ai_vision
from nvr.vehicle_motion import moving_vehicles
from testlab.test_vehicle_motion import car, frame


BOX = (.20, .10, .60, .80)


def panel(body=(128, 128, 128), lights=True):
    # OpenCV orders the channels blue, green, red.
    data = np.full((100, 200, 3), 64, dtype=np.uint8)
    data[10:90, 40:160] = body
    data[12:42, 49:151] = (68, 77, 82)
    if lights:
        for x in (52, 130):
            data[42:57, x:x+18] = (11, 13, 205)
            data[45:53, x+2:x+16] = (7, 7, 255)
        data[29:34, 78:122] = (25, 26, 225)
        data[78:, 50:150] = (5, 10, 182)
    return data


def moving(states):
    return moving_vehicles([frame(dict(car(18+20*i), _paint=s)) for i,s in enumerate(states)])


class BodyPaint(unittest.TestCase):
    def test_two_lamps_center_strip_and_reflection_do_not_establish_red(self):
        for shade in (35, 65, 120, 212):
            for with_lights in (False, True):
                a = panel((shade,)*3, with_lights)
                for k in (1, 2, 3):
                    self.assertNotEqual(ai_vision._paint(a[::k,::k], BOX, 110), 'red')

    def test_real_red_body_needs_visible_panels_even_with_lights(self):
        for lights in (False, True):
            a = panel((43, 58, 185), lights)
            for k in (1, 2, 3):
                self.assertEqual(ai_vision._paint(a[::k,::k], BOX, 110), 'red')
            self.assertEqual(ai_vision._paint(a, BOX, 18), 'unknown')

    def test_outside_light_small_box_and_blank_pixels(self):
        a = panel()
        a[:, :38] = a[:, 165:] = (34, 35, 183)
        self.assertEqual(ai_vision._paint(a, BOX, 130), 'lit')
        self.assertEqual(ai_vision._paint(a, (.2,.6,.04,.01), 130), 'unknown')
        for value in (0, 255):
            self.assertEqual(ai_vision._paint(np.full_like(a, value), BOX, 90), 'unknown')

    def test_short_flash_single_appearance_and_stationary_car(self):
        for states in (['lit', 'red', 'lit'], ['unknown', 'red'], ['red', 'lit']):
            matched = [obj for row in moving(states) for obj in row]
            self.assertTrue(matched)
            self.assertFalse(any(o['_paint']=='red' for o in matched))
        a = dict(car(72), _paint='red')
        self.assertEqual(moving_vehicles([frame(a), frame(a)]), [[], []])
        lone = moving_vehicles([frame(), frame(a), frame()])[1]
        self.assertEqual(lone[0]['_paint'], 'lit')
        self.assertEqual(a['_paint'], 'red')

    def test_red_supported_on_the_same_vehicle_only(self):
        rows = moving(['red', 'red'])
        self.assertEqual([row[0]['_paint'] for row in rows], ['red', 'red'])
        # A different car at the far side cannot substantiate a red claim.
        pair = [frame(dict(car(x), _paint='red')) for x in (8, 118)]
        self.assertFalse(any(o['_paint']=='red' for row in moving_vehicles(pair) for o in row))

    def test_keep_type_when_unclear_and_obey_selected_locale(self):
        for place, noun in (('es-PR','Carro'),('es-AR','Auto'),('es-ES','Coche')):
            for text in ('Carro rojo','Carro ROJO oscuro','Carro color vino','Guagua roja','Carro con luces rojas'):
                self.assertEqual(gemma._vehicle_summary(text, place, ('car','lit')), noun)
        for text in ('Red car', 'Reddish car', 'Crimson car', 'A car with red brake lights'):
            self.assertEqual(gemma._vehicle_summary(text, 'en-US', ('car','lit')), 'Car')
        self.assertEqual(gemma._vehicle_summary('Red bus', 'en-US', ('bus','lit')), 'Bus')
        self.assertEqual(gemma._vehicle_summary('Camión rojo', 'es-PR', ('truck','unknown')), 'Camión')
        self.assertEqual(gemma._vehicle_summary('Silver car', 'en-US', ('car','unknown')), 'Car')
        self.assertEqual(gemma._vehicle_summary('Carro rojo', 'es-PR', ('car','red')), 'Carro rojo')
        self.assertEqual(gemma._vehicle_summary('Blue car', 'en', ('car','lit')), 'Blue car')
        self.assertEqual(gemma._vehicle_summary('Carro gris', 'es-PR', ('car','red')), 'Carro gris')
        self.assertIn('luces de freno',gemma._regional_prompt('es-PR',False))
        self.assertIn('brake lights',gemma._regional_prompt('en',False))
        self.assertNotIn('freno',gemma._regional_prompt('es-PR',True))


    def test_car_with_one_bright_bar_or_road_reflection(self):
        for body in ((60, 56, 59), (87, 97, 117), (20, 127, 202), (141, 137, 139)):
            for start, end in ((33, 56), (39, 55), (60, 84), (68, 90)):
                for color in ((26, 32, 223), (5, 8, 254)):
                    data = panel(body, lights=False)
                    data[start:end, 42:158] = color
                    self.assertNotEqual(ai_vision._paint(data, BOX, 100), 'red')

    def test_overlapping_frames_can_withdraw_color_without_changing_the_photo(self):
        samples = [frame(dict(car(x), _paint=color))
                   for x, color in ((10, 'red'), (28, 'red'), (46, 'lit'))]
        event = ai_worker.Event(frames=[b'a', b'b'], times=[200, 700], samples=samples[:2])
        event.classify()
        self.assertEqual(event.vehicle_paint, ('car', 'red'))
        self.assertEqual((event.best, event.best_ms), (b'a', 200))
        event.frames.append(b'c')
        event.times.append(1200)
        event.samples.append(samples[2])
        event.classify()
        self.assertEqual(event.vehicle_paint, ('car', 'lit'))
        self.assertEqual((event.best, event.best_ms), (b'a', 200))

    def test_uses_the_existing_decode_and_never_marks_people(self):
        from unittest.mock import Mock, patch
        for enabled in (False, True):
            detector = ai_vision.Vision.__new__(ai_vision.Vision)
            detector.paint = enabled
            detector.cv = Mock()
            image = panel()
            detector.cv.resize.return_value = image
            detector.cv.cvtColor.return_value = image[:90, :160, 1].copy()
            detector._image = Mock(return_value=image)
            detector._objects = Mock(return_value=[dict(label=k, box=BOX) for k in
                                                  ('car', 'person', 'motorcycle', 'dog')])
            with patch.object(ai_vision, '_paint', wraps=ai_vision._paint) as check:
                result, gray = detector.sample(b'fixture')
            detector._image.assert_called_once_with(b'fixture')
            self.assertEqual(check.call_count, 2 if enabled else 0)
            self.assertEqual([o['label'] for o in result if '_paint' in o],
                             ['car', 'motorcycle'] if enabled else [])
            self.assertIs(gray, detector.cv.cvtColor.return_value)

    def test_repeated_slice_is_rejected_before_object_or_paint_inference(self):
        from unittest.mock import Mock
        detector = ai_vision.Vision.__new__(ai_vision.Vision)
        detector.paint = True
        detector.cv = Mock()
        detector._image = Mock(return_value=panel())
        detector._objects = Mock()
        gray = np.random.default_rng(72).integers(10, 230, (90, 160), dtype=np.uint8)
        gray[23:] = gray[22]
        detector.cv.cvtColor.return_value = gray
        with self.assertRaisesRegex(ValueError, 'incomplete picture'):
            detector.sample(b'fixture')
        detector._objects.assert_not_called()

    def test_a_busy_camera_keeps_the_evidence_of_its_replacement_job_only(self):
        from unittest.mock import patch
        worker = ai_worker.Analysis(object(), gemma_dir='unused')
        for i, name in enumerate('abcd'):
            worker.enqueue(1, (i, name, 10), [b'previous'], True, ('car', 'red'))
        key = (6, 'a', 90)
        worker.enqueue(2, key, [b'fresh'], True, ('car', 'lit'))
        with (patch.object(ai_worker, 'reserve', return_value=1 << 40),
              patch.object(ai_worker.C, 'db'),
              patch.object(ai_worker.C, 'close_db'),
              patch.object(worker, 'save_caption', return_value=True) as saved,
              patch.object(ai_worker.ai, 'effective_locale', return_value='es-PR'),
              patch.object(gemma, 'describe', return_value='Carro') as caption):
            worker.dispatch(3)
            worker.task.join(2)
            self.assertFalse(worker.task.is_alive())
            self.assertEqual(caption.call_args.args[0], [b'fresh'])
            self.assertEqual(caption.call_args.kwargs['vehicle'], ('car', 'lit'))
            saved.assert_called_once_with(key, 'Carro')

    def test_uncertain_names_and_other_descriptions_of_tail_lights(self):
        for text in ('Carro encarnado', 'Carro color rubí', 'Carro rojizo',
                     'Carro con luces coloradas', 'Carro de color vino'):
            self.assertEqual(gemma._vehicle_summary(text, 'es-PR', ('car', 'lit')), 'Carro')
        for text in ('Maroon sedan', 'Car with brake lamps', 'Ruby-red car', 'Car, scarlet'):
            self.assertEqual(gemma._vehicle_summary(text, 'en-US', ('car', 'lit')), 'Car')
        self.assertEqual(gemma._vehicle_summary('Carro rojo', 'es-PR', None), 'Carro')
        self.assertEqual(gemma._vehicle_summary('Carro con luces rojas', 'es-PR', ('car', 'red')), 'Carro')
        self.assertEqual(gemma._vehicle_summary('Red car', 'en', ('car', 'red')), 'Red car')
        self.assertEqual(gemma._vehicle_summary('Carro plateado', 'es-PR', ('car', 'lit')), 'Carro plateado')

    def test_evidence_tied_to_caption_subject(self):
        samples = [frame(dict(car(x), _paint='red')) for x in (10, 26)]
        event = ai_worker.Event(frames=[b'a', b'b'], samples=samples)
        event.classify()
        self.assertEqual(event.vehicle_paint, ('car','red'))
        event.samples.append(frame(car(46,label='person')))
        event.frames.append(b'c')
        event.classify()
        self.assertFalse(event.best_has_vehicle)
        self.assertIsNone(event.vehicle_paint)

