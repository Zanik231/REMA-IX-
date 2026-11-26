import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch

from rema_parser import cian_captcha
from rema_parser.records import SourceError

spec = importlib.util.spec_from_file_location("rotation_worker", Path(__file__).resolve().parents[1] / "scripts/cian_rotation_worker.py")
worker = importlib.util.module_from_spec(spec)
spec.loader.exec_module(worker)


class CianCaptchaTests(unittest.TestCase):
    def test_circular_probability_near_zero(self):
        values = [0.0] * 360
        values[359], values[0], values[1] = .25, .5, .25
        angle, confidence = worker.decode(values)
        self.assertEqual(angle, 0)
        self.assertEqual(confidence, 1)

    def test_invalid_model_distribution_is_rejected(self):
        for values in ([0] * 360, [float('nan')] * 360, [-1] * 360, [1] * 359):
            with self.assertRaises(ValueError):
                worker.decode(values)

    def test_rotation_consistency_and_direction(self):
        result = worker.combine([(210, .9, 0), (120, .9, 90), (30, .9, 180), (300, .9, 270)])
        self.assertEqual(result['correction_cw'], 150)
        self.assertFalse(result['abstain'])

    def test_low_confidence_or_disagreement_abstains(self):
        self.assertTrue(worker.combine([(210, .4, 0), (120, .9, 90)])['abstain'])
        self.assertTrue(worker.combine([(210, .9, 0), (200, .9, 90)])['abstain'])

    def test_slider_both_directions_and_bounds(self):
        self.assertEqual(cian_captcha.slider_distance(90, 2, 225), 45)
        self.assertEqual(cian_captcha.slider_distance(90, -2, 225), 135)
        for scale, travel in ((0, 225), (float('nan'), 225), (1, 30)):
            with self.assertRaises(SourceError):
                cian_captcha.slider_distance(90, scale, travel)

    def test_unfamiliar_challenge_does_not_move_mouse(self):
        page = MagicMock(frames=[])
        self.assertFalse(cian_captcha.try_solve(page, 'h1'))
        page.mouse.down.assert_not_called()

    def test_uncertain_prediction_does_not_move_mouse(self):
        page, frame = MagicMock(), MagicMock()
        page.frames = [frame]
        frame.locator.return_value.count.return_value = 1
        with patch.object(cian_captcha, 'predict_image', return_value={
                'correction_cw': 150, 'confidence': .4, 'equivariance_error': 1, 'abstain': True}):
            self.assertFalse(cian_captcha.try_solve(page, 'h1'))
        page.mouse.down.assert_not_called()

    def test_worker_uses_local_files_and_no_shell(self):
        prediction = dict(correction_cw=150, confidence=.9, equivariance_error=1, abstain=False)
        with patch.object(Path, 'is_file', return_value=True), patch.object(cian_captcha.subprocess, 'run') as run:
            run.return_value = SimpleNamespace(returncode=0, stdout=json.dumps(prediction))
            self.assertEqual(cian_captcha.predict_image(Path('image.png')), prediction)
            self.assertNotIn('shell', run.call_args.kwargs)
            self.assertIn('--image', run.call_args.args[0])

    def test_worker_timeout_falls_back_to_manual(self):
        with patch.object(Path, 'is_file', return_value=True), patch.object(cian_captcha.subprocess, 'run') as run:
            run.side_effect = cian_captcha.subprocess.TimeoutExpired('worker', 60)
            with self.assertRaises(SourceError):
                cian_captcha.predict_image(Path('image.png'))


if __name__ == '__main__':
    unittest.main()
