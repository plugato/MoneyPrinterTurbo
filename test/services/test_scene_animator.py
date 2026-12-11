import os
import tempfile
import unittest
from unittest import mock

import numpy as np
from moviepy import VideoClip
from PIL import Image

from app.services import scene_animator, slideshow


class SceneAnimatorTests(unittest.TestCase):
    def test_choose_keeps_hook_and_longest(self):
        scenes = [("a", 2.0), ("b", 4.0), ("c", 1.0), ("d", 3.5), ("e", 2.5)]
        self.assertEqual(scene_animator._choose(scenes, 3), [0, 1, 3])
        self.assertEqual(scene_animator._choose(scenes, -1), [0, 1, 2, 3, 4])
        self.assertEqual(scene_animator._choose(scenes, 10), [0, 1, 2, 3, 4])

    def test_frames_follow_wan_rule(self):
        for sec in (0.5, 2.0, 3.3, 9.0):
            n = scene_animator._frames_for(sec)
            self.assertEqual((n - 1) % 4, 0)
            self.assertTrue(17 <= n <= scene_animator.MAX_FRAMES)

    def test_size_keeps_aspect_in_multiples_of_16(self):
        w, h = scene_animator._size((1080, 1920))
        self.assertEqual((w % 16, h % 16), (0, 0))
        self.assertAlmostEqual(h / w, 1920 / 1080, delta=0.05)

    def test_prepare_off_returns_same_scenes(self):
        scenes = [("x.jpg", 2.0)]
        with mock.patch.dict(scene_animator.config.app, {"comfyui_animate_scenes": 0}):
            self.assertIs(scene_animator.prepare(scenes, "/tmp", (1080, 1920)), scenes)

    def test_prepare_failure_keeps_still_image(self):
        with tempfile.TemporaryDirectory() as d:
            img = os.path.join(d, "a.png")
            Image.new("RGB", (64, 64), "red").save(img)
            scenes = [(img, 2.0), (img, 3.0)]
            with mock.patch.dict(scene_animator.config.app, {"comfyui_animate_scenes": 6}), \
                    mock.patch.object(scene_animator.comfyui_local, "is_enabled", return_value=True), \
                    mock.patch.object(scene_animator.comfyui_local, "_unload_ollama"), \
                    mock.patch.object(scene_animator, "animate_image", side_effect=RuntimeError("gpu")):
                self.assertEqual(scene_animator.prepare(scenes, d, (1080, 1920)), scenes)


class SlideshowWithClipsTests(unittest.TestCase):
    def test_mixes_images_and_clips(self):
        with tempfile.TemporaryDirectory() as d:
            img = os.path.join(d, "a.png")
            Image.new("RGB", (90, 160), (200, 30, 30)).save(img)
            clip_path = os.path.join(d, "b.mp4")
            clip = VideoClip(lambda t: np.full((96, 54, 3), int(40 + 100 * t), np.uint8), duration=1.0)
            clip.write_videofile(clip_path, fps=16, codec="libx264", audio=False, logger=None)
            make = slideshow._frame_function([(img, 1.0), (clip_path, 1.0)], (90, 160), 2.0)
            self.assertEqual(make(0.2).shape, (160, 90, 3))
            late, early = make(1.9)[80, 45, 0], make(1.3)[80, 45, 0]
            self.assertGreater(int(late), int(early))  # o clipe avança no tempo
            out = os.path.join(d, "out.mp4")
            slideshow.render([(img, 1.0), (clip_path, 1.0)], out, (90, 160), workers=1, animate=False)
            self.assertTrue(os.path.getsize(out) > 0)


if __name__ == "__main__":
    unittest.main()
