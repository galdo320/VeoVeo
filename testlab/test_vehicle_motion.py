"""Synthetic, in-memory traffic scenes. No models or camera files required."""
import unittest
from unittest.mock import patch

import numpy as np

from nvr.vehicle_motion import Parking, moving_vehicles, supported_people


def car(x, y=38, label='car', score=.85, width=28, height=14):
    return dict(label=label, score=score, box=[x/160, y/90, width/160, height/90])


def frame(*detections, visible=None, base=45):
    gray = np.full((90,160), base, dtype=np.uint8)
    for d in detections if visible is None else visible:
        x, y, w, h = np.rint(np.asarray(d['box'])*[160,90,160,90]).astype(int)
        gray[y:y+h, x:x+w] = base + (40 if d['label'] == 'person' else 110)
    return list(detections), gray


class PersonMotionTests(unittest.TestCase):
    def test_only_confident_detections_without_comparable_images(self):
        weak, strong = car(40, label='person', score=.5), car(100, label='person')
        isolated = frame(weak, strong)
        self.assertEqual(supported_people([isolated])[0][0], [strong])
        self.assertEqual(supported_people([isolated, ([], None)])[0][0], [strong])

    def test_small_posture_change_supports_repeated_person(self):
        a = car(40, label='person', score=.50, width=10, height=24)
        first, second = frame(a), frame(a)
        second[1][43:47, 42:46] += 32
        self.assertEqual([v for v, _ in supported_people([first, second])], [[a], [a]])
        self.assertFalse(supported_people([first, ([], second[1])])[0][0])

    def test_repeated_person_does_not_pass_on_global_noise(self):
        a = car(40, label='person', score=.51)
        for stride in (3, 10):
            first, second = frame(a), frame(a)
            second[1][:, ::stride] += 32
            self.assertEqual([v for v, _ in supported_people([first, second])], [[], []])


class VehicleMotionTests(unittest.TestCase):
    def test_requires_temporal_evidence(self):
        a = car(45)
        self.assertEqual(moving_vehicles([]), [])
        self.assertEqual(moving_vehicles([frame(a)]), [[]])
        self.assertEqual(moving_vehicles([([a], None), frame(a), ([], None)]), [[],[],[]])

    def test_parked_vehicles_remain_quiet_when_lighting_or_type_changes(self):
        parked = [car(8), car(81)]
        samples = [frame(car(8+i%3), car(80-i%2, label=kind), visible=parked, base=base)
                   for i, (kind,base) in enumerate([('car',45),('truck',120),('bus',80),('car',60)])]
        self.assertEqual(moving_vehicles(samples), [[]]*4)

    def test_detector_jump_on_same_pixels_is_not_motion(self):
        samples = [frame(car(x), visible=[car(60)]) for x in (60,72,53,61)]
        self.assertEqual(moving_vehicles(samples), [[]]*4)

    def test_missed_detection_is_not_an_arrival(self):
        a = car(50)
        self.assertEqual(moving_vehicles([frame(visible=[a]), frame(a), frame(visible=[a])]),
                         [[],[],[]])

    def test_moving_person_over_parked_car_with_detection_gap(self):
        a = car(50)
        person = car(53, 21, 'person', width=22, height=48)
        samples = [frame(a),frame(person,visible=[a,person]),frame(person,visible=[a,person]),frame(a)]
        self.assertEqual(moving_vehicles(samples), [[]]*4)

    def test_change_elsewhere_or_only_a_sliver_is_not_enough(self):
        a = car(50)
        samples = [frame(visible=[a]),frame(a,visible=[car(51),car(120)]),frame(visible=[a])]
        self.assertEqual(moving_vehicles(samples), [[],[],[]])

    def test_arriving_and_leaving(self):
        a = car(30)
        self.assertEqual(moving_vehicles([frame(),frame(a),frame(a)]), [[],[a],[]])
        self.assertEqual(moving_vehicles([frame(a),frame(a),frame()]), [[],[a],[]])

    def test_parked_cars_not_reported_in_moving_truck_scene(self):
        parked = [car(5,6), car(88,9)]
        drive = [car(x, label='truck') for x in (12,25,37)]
        samples = [frame(*parked,d) for d in drive]
        self.assertEqual(moving_vehicles(samples), [[d] for d in drive])
        self.assertIs(moving_vehicles(samples)[0][0], drive[0])

    def test_slow_motion_accumulates_across_several_samples(self):
        drive = [car(x) for x in range(50,63,2)]
        result = moving_vehicles([frame(d) for d in drive])
        self.assertEqual(result[0], [drive[0]])
        self.assertEqual(result[-1], [drive[-1]])

    def test_fast_single_frame_requires_strong_local_change_and_score(self):
        passing = car(87, label='motorcycle')
        self.assertEqual(moving_vehicles([frame(),frame(passing),frame()]), [[],[passing],[]])
        self.assertEqual(moving_vehicles([frame(),frame(car(87, score=.42)),frame()]), [[],[],[]])
        self.assertEqual(moving_vehicles([frame(),frame(passing),frame(visible=[passing])]),
                         [[],[],[]])

    def test_multiple_types_for_one_track_do_not_create_spurious_tags(self):
        a, b, c = car(12), car(24, label='truck'), car(36)
        duplicate = car(13, label='bus',score=.51)
        self.assertEqual(moving_vehicles([frame(a,duplicate,visible=[a]),frame(b),frame(c)]),
                         [[a],[],[c]])

    def test_arrival_relies_on_consistent_vehicle_type(self):
        a, b = car(20, label='bus',score=.42), car(21)
        self.assertEqual(moving_vehicles([frame(),frame(a),frame(b),frame(b)]),
                         [[],[],[b],[]])

    def test_unchanged_full_scene_with_exposure_shift(self):
        a = car(20)
        self.assertEqual(moving_vehicles([frame(base=35),frame(a,visible=[],base=120)]),[[],[]])

    def test_local_headlight_glare_on_parked_car_with_detection_loss(self):
        a = car(40)
        glare = frame(visible=[a])
        glare[1][38:52,40:68] = 230
        self.assertEqual(moving_vehicles([frame(a),glare]), [[],[]])
        self.assertEqual(moving_vehicles([glare,frame(a)]), [[],[]])

    def test_parked_vehicle_starts_driving(self):
        a, b = car(40), car(60)
        self.assertEqual(moving_vehicles([frame(a),frame(a),frame(b)])[-1], [b])

    def test_missed_frame_preserves_positions_and_inputs(self):
        a, b = car(10), car(22)
        first, last = frame(a), frame(b)
        first[1].flags.writeable = last[1].flags.writeable = False
        self.assertEqual(moving_vehicles([first,([],None),last]), [[a],[],[b]])
        self.assertEqual(first[0], [car(10)])

    def test_stationary_box_shrinks_at_one_end_with_occlusion(self):
        a, b = car(28), car(45, width=11)
        samples = [frame(a), frame(b), frame(a)]
        self.assertEqual(moving_vehicles(samples), [[],[],[]])

    def test_reappearance_after_detection_gap_is_not_a_departure(self):
        a = car(34)
        samples = [frame(a), frame(a), frame(), frame(), frame(), frame(a), frame(a)]
        self.assertEqual(moving_vehicles(samples), [[]]*len(samples))

    def test_crossing_vehicle_does_not_inherit_occluded_truck_label(self):
        truck = car(60, label='truck', score=.95)
        passing = [car(52), car(68)]
        samples = ([frame(truck)]*4 +
                   [frame(d, visible=[truck,d]) for d in passing] + [frame(truck)]*2)
        self.assertEqual(moving_vehicles(samples), [[]]*4 + [[d] for d in passing] + [[]]*2)

    def test_camera_shift_moves_textured_background_too(self):
        a, b = car(30, width=10), car(34, width=10)
        first, second = frame(a), frame(b)
        first[1][:30, ::8] = 230
        first[1][:30, 1::8] = 230
        first[1][60:, ::8] = 230
        first[1][60:, 1::8] = 230
        second[1][:] = np.roll(first[1], 4, axis=1)
        self.assertEqual(moving_vehicles([first,second]), [[],[]])
        self.assertEqual(moving_vehicles([frame(a),frame(b)]), [[a],[b]])

    def test_long_parked_vehicle_ignores_flash_but_can_drive_away(self):
        a, b = car(40, label='truck'), car(55, label='truck')
        parking = Parking()
        with patch('nvr.vehicle_motion.time.monotonic', return_value=0):
            self.assertEqual(moving_vehicles([frame(a)]*3, parking), [[]]*3)
        with patch('nvr.vehicle_motion.time.monotonic', return_value=13*3600):
            hidden = [frame(a),frame()]
            self.assertEqual(moving_vehicles(hidden, parking), [[],[]])
            self.assertEqual(moving_vehicles(hidden, Parking()), [[a],[]])
            self.assertEqual(moving_vehicles([frame(a), frame(b)], parking), [[a],[b]])
        with patch('nvr.vehicle_motion.time.monotonic', return_value=25*3600):
            self.assertEqual(moving_vehicles(hidden, parking), [[a],[]])

    def test_memory_contains_only_bounded_positions_and_times(self):
        parking = Parking()
        for i in range(50):
            moving_vehicles([frame(car((i%10)*14, (i//10)*12, width=8, height=6))]*3, parking)
        self.assertEqual(len(parking.spots),24)
        for box, timestamp in parking.spots:
            self.assertTrue(len(box)==4 and all(isinstance(x,int) for x in box))
            self.assertIsInstance(timestamp,float)
