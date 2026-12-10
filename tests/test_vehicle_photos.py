import json
import shutil
import tempfile
import unittest
from hashlib import sha256
from pathlib import Path
from unittest.mock import patch

from PIL import Image

from test_cli import DATASET, cli


class VehiclePhotoTests(unittest.TestCase):
    def test_standalone_photo_command_handles_rotated_jpeg(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "rotated.jpeg"
            image = Image.effect_noise((224, 320), 36).convert("RGB")
            exif = Image.Exif()
            exif[274] = 6
            image.save(path, exif=exif)
            run = cli("photo", path)
            self.assertEqual(run.returncode, 0, run.stderr)
            row = json.loads(run.stdout)
            self.assertEqual(row["attributes"]["image_size"], [320, 224])
            self.assertEqual(row["attributes"]["media_kind"], "photo")
            self.assertIsInstance(row["attributes"]["detections"], list)

    def test_regular_png_and_webp_are_processed_as_photos(self):
        from vericlaim.images import image_evidence

        with tempfile.TemporaryDirectory() as tmp:
            image = Image.effect_noise((320, 224), 40).convert("RGB")
            for suffix in ("png", "webp"):
                with self.subTest(suffix=suffix):
                    path = Path(tmp) / f"photo.{suffix}"
                    image.save(path)
                    attrs = image_evidence(path.name, path, 1)["attributes"]
                    self.assertEqual(attrs.get("media_kind"), "photo")
                    self.assertIsInstance(attrs["detections"], list)
                    self.assertTrue(attrs["model_id"])

    def test_photo_attachment_is_scored_locally_and_can_be_replayed(self):
        # Generated pixels exercise the ingress contract. Detection quality is
        # measured separately on independently held-out VehiDE photographs.
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            dataset = root / "claims"
            shutil.copytree(DATASET, dataset)
            shutil.copytree(DATASET.parent / "sample-claim", root / "sample-claim")
            image = Image.effect_noise((320, 224), 32).convert("RGB")
            photo = dataset / "attachment.jpg"
            image.save(photo, quality=85)
            claims_file = dataset / "claims.json"
            claims = json.loads(claims_file.read_text())
            claims[0]["attachments"][0] = photo.name
            claims_file.write_text(json.dumps(claims))
            saved = root / "evidence.json"
            run = cli("run", "CLM-SYN-001", "--dataset", dataset, "--save-store", saved)
            self.assertEqual(run.returncode, 0, run.stderr)
            store = json.loads(saved.read_text())
            row, = [e for e in store["evidences"] if e["source_type"] == "image"]
            attrs = row["attributes"]
            self.assertEqual(attrs.get("media_kind"), "photo")
            self.assertEqual(attrs["sha256"], sha256(photo.read_bytes()).hexdigest())
            self.assertEqual(row["source_ref"], photo.name)
            self.assertTrue(attrs["model_id"])
            self.assertEqual(attrs["image_size"], [320, 224])
            self.assertIsInstance(attrs["detections"], list)
            for detection in attrs["detections"]:
                self.assertTrue(detection["label"])
                self.assertTrue(0 <= detection["score"] <= 1)
                x1, y1, x2, y2 = detection["bbox"]
                self.assertTrue(0 <= x1 < x2 <= 1 and 0 <= y1 < y2 <= 1)
            shutil.rmtree(dataset)
            replay = cli("replay", saved)
            self.assertEqual(replay.returncode, 0, replay.stderr)
            self.assertEqual(json.loads(run.stdout), json.loads(replay.stdout))

    def test_photo_command_can_reproduce_each_detector(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "car.jpg"
            Image.effect_noise((320, 224), 36).convert("RGB").save(path)
            ids = []
            for model in ("v1", "v2"):
                result = cli("photo", path, "--model", model)
                self.assertEqual(result.returncode, 0, result.stderr)
                ids.append(json.loads(result.stdout)["attributes"]["model_id"])
            self.assertNotEqual(*ids)

    def test_png_photo_with_jpeg_suffix(self):
        from vericlaim.images import image_evidence

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "attachment.jpg"
            Image.effect_noise((224, 224), 32).save(path, format="PNG")
            self.assertTrue(image_evidence(path.name, path, 1)["attributes"]["model_id"])

    def test_unreadable_jpeg_yields_an_abstention(self):
        from vericlaim.images import image_evidence

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "bad.jpg"
            path.write_bytes(b"incomplete photo")
            row = image_evidence("bad.jpg", path, 2)
            self.assertEqual(row["attributes"].get("media_kind"), "photo")
            self.assertEqual(row["attributes"]["damage"], "unknown")
            self.assertEqual(row["attributes"]["reason"], "The attachment could not be decoded as JPEG, PNG or WebP.")
            self.assertEqual(row["confidence"], 0)

    def test_missing_model_is_reported_as_an_installation_error(self):
        from vericlaim import photo_model
        from vericlaim.errors import ClaimError
        from vericlaim.images import image_evidence

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "car.jpg"
            Image.new("RGB", (224, 224)).save(path)
            photo_model._load_model.cache_clear()
            with patch.object(photo_model, "WEIGHTS", Path(tmp) / "missing.json"):
                with self.assertRaises(ClaimError) as caught:
                    image_evidence(path.name, path, 1, model="v1")
            self.assertEqual(caught.exception.code, "photo_model_unavailable")
