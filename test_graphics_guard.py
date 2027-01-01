import unittest
import cv2
import numpy as np
from graphics_guard import has_graphics, fit_original, stable_modes


class GraphicsGuardTests(unittest.TestCase):
    def test_text_and_chart_outside_speaker(self):
        frame = np.full((360, 640, 3), 85, np.uint8)
        face = [(480, 155, 95, 130)]
        self.assertFalse(has_graphics(frame, face))
        cv2.rectangle(frame, (12, 20), (290, 310), (245, 245, 245), -1)
        for y in (54, 77, 100):
            cv2.putText(frame, "BUSINESS GROWTH", (25, y),
                        cv2.FONT_HERSHEY_SIMPLEX, .55, (30, 30, 30), 1)
        for y in range(150, 280, 30):
            cv2.line(frame, (32, y), (270, y), (60, 60, 60), 1)
        for x in range(50, 270, 40):
            cv2.line(frame, (x, 140), (x, 285), (60, 60, 60), 1)
        self.assertTrue(has_graphics(frame, face))

    def test_full_frame_and_hold(self):
        frame = np.zeros((360, 640, 3), dtype=np.uint8)
        frame[:, :320] = (0, 0, 255)
        frame[:, 320:] = (255, 0, 0)
        self.assertTrue(has_graphics(frame, []))
        out = fit_original(frame, 108, 192)
        self.assertEqual(out.shape, (192, 108, 3))
        self.assertEqual(tuple(out[72, 20]), (0, 0, 255))
        self.assertEqual(tuple(out[72, 88]), (255, 0, 0))
        modes = stable_modes([False, False, True, False, False], 10, 2)
        self.assertEqual(modes.tolist(), [False, False, True, True, True, True, True, True, False, False])
