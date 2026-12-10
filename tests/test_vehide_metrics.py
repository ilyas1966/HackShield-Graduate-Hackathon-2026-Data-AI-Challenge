import tempfile
import unittest
from pathlib import Path

from PIL import Image

from evaluation.vehide.evaluate import reference_boxes, score_photo, summarize


class VehiDEMetricsTests(unittest.TestCase):
    def test_each_region_and_detection_matches_at_most_once(self):
        box = [0.2, 0.2, 0.4, 0.4]
        references = [("scratch", box), ("dent", [0.5, 0.5, 0.8, 0.8])]
        detections = [{"bbox": box, "score": score} for score in (0.9, 0.8)]
        row = score_photo(references, detections)
        self.assertEqual((row["tp"], row["fp"], row["fn"]), (1, 1, 1))
        self.assertEqual(row["by_category"]["dent"]["matched"], 0)

    def test_abstention_counts_as_a_miss_and_empty_reference_is_retained(self):
        box = [0.0, 0.0, 1.0, 1.0]
        abstained = score_photo([("scratch", box)], [])
        spurious = score_photo([], [{"bbox": box, "score": 1.0}])
        scores = summarize([abstained, spurious])
        self.assertEqual((scores["tp"], scores["fp"], scores["fn"]), (0, 1, 1))
        self.assertEqual(scores["photos_without_detections"], 1)
        self.assertEqual(scores["f1"], 0.0)

    def test_iou_threshold_is_inclusive(self):
        reference = [("damage", [0, 0, 1, 1])]
        row = score_photo(reference, [{"bbox": [0, 0, 1, 0.5], "score": 0.6}])
        self.assertEqual(row["tp"], 1)

    def test_raw_polygon_uses_same_display_orientation_as_detector(self):
        region = {"class": "scratch", "all_x": [0, 50, 50, 0], "all_y": [0, 0, 25, 25]}
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "rotated.jpg"
            image = Image.new("RGB", (100, 100))
            exif = image.getexif()
            exif[274] = 6
            image.save(path, exif=exif)
            self.assertEqual(reference_boxes({"regions": [region]}, path), [("scratch", [0.75, 0, 1, 0.5])])
