import unittest

from vericlaim.visual_consistency import visual_conflicts


class VisualComparisonTests(unittest.TestCase):
    def compare(self, description, view, damage, confidence=1.0):
        form = {"confidence": 1.0, "attributes": {"type": "collision", "description": description}}
        image = {"evidence_id": "ev-image-one", "source_type": "image", "confidence": confidence,
                 "attributes": {"view": view, "damage": damage}}
        return visual_conflicts([image], form, 0.8)

    def test_explicit_intact_declarations_conflict_with_visible_mark(self):
        for description in ("No rear damage.", "No visible damage anywhere.", "L’arrière est intact."):
            with self.subTest(description=description):
                self.assertIn("ev-image-one", self.compare(description, "rear", "marked"))

    def test_observations_about_a_door_use_the_side_view(self):
        for description in ("The front door is dented.", "La portière avant est rayée."):
            with self.subTest(description=description):
                self.assertTrue(self.compare(description, "side", "unmarked"))
                self.assertFalse(self.compare(description, "front", "unmarked"))

    def test_ambiguous_or_weak_evidence_does_not_flag(self):
        for description in ("Rear impact.", "Could the rear be dented?", "Inspect the rear for dents.",
                            "No visible damage on the side.", "The front and rear show damage.",
                            "The rear is dented. The rear is intact."):
            with self.subTest(description=description):
                self.assertFalse(self.compare(description, "rear", "unmarked"))
        self.assertFalse(self.compare("The rear is dented.", "rear", "unmarked", 0.4))
