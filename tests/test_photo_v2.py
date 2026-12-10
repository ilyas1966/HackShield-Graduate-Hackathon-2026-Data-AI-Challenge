import unittest

import numpy as np
from PIL import Image

from vericlaim.photo_v2 import image_features, predict_photo


class ChallengerTests(unittest.TestCase):
    def test_spatial_features_distinguish_mirrored_scenes(self):
        image = Image.new("RGB", (240, 160), "white")
        image.paste("black", (0, 0, 70, 150))
        mirror = image.transpose(Image.Transpose.FLIP_LEFT_RIGHT)
        self.assertFalse(np.allclose(image_features(image), image_features(mirror)))

    def test_packaged_challenger_returns_normalized_regions(self):
        result = predict_photo(Image.new("RGB", (320, 240), "grey"))
        self.assertEqual(result["model_id"], "vehide-spatial-v2")
        self.assertGreaterEqual(result["score"], 0)
        self.assertLessEqual(result["score"], 1)
        for region in result["detections"]:
            x1, y1, x2, y2 = region["bbox"]
            self.assertTrue(0 <= x1 < x2 <= 1 and 0 <= y1 < y2 <= 1)
            self.assertEqual(region["label"], "visible_damage")
