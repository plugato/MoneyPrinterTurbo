import json
import os
import shutil
import tempfile
import unittest
from concurrent.futures import Future
from unittest.mock import MagicMock, PropertyMock, patch

from app.services import task as tm
from app.services.state import MemoryState


class TestManualPublish(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.task_id = "4a9e2617-39e4-4d6e-a19d-2b9a574defe7"
        self.task_path = os.path.join(self.root, self.task_id)
        os.makedirs(self.task_path)
        with open(os.path.join(self.task_path, "final-1.mp4"), "wb") as f:
            f.write(b"video")
        with open(os.path.join(self.task_path, "script.json"), "w", encoding="utf-8") as f:
            json.dump(
                {
                    "script": "Os animes mudaram o cotidiano.",
                    "params": {"video_subject": "animes no cotidiano", "video_language": "pt-BR"},
                },
                f,
            )

        def task_dir(sub_dir=""):
            return os.path.join(self.root, sub_dir) if sub_dir else self.root

        service = tm.upload_post.upload_post_service
        self.state = MemoryState()
        self.patches = [
            patch.object(tm.utils, "task_dir", side_effect=task_dir),
            patch.object(tm.sm, "state", self.state),
            patch.object(service, "is_configured", return_value=True),
            patch.object(
                type(service), "platforms", new_callable=PropertyMock,
                return_value=["youtube", "tiktok"],
            ),
        ]
        for p in self.patches:
            p.start()
        with tm._cross_post_registry_lock:
            tm._cross_post_futures.clear()

    def tearDown(self):
        for p in reversed(self.patches):
            p.stop()
        with tm._cross_post_registry_lock:
            tm._cross_post_futures.clear()
        shutil.rmtree(self.root, ignore_errors=True)

    def test_publishes_task_unknown_to_this_process(self):
        """After a restart the task only exists on disk; publishing still works."""
        with patch.object(tm, "_schedule_cross_post", return_value=None) as schedule:
            platforms = tm.publish_task(self.task_id)

        self.assertEqual(platforms, ["youtube", "tiktok"])
        kwargs = schedule.call_args.kwargs
        self.assertEqual(kwargs["video_paths"], [os.path.join(self.task_path, "final-1.mp4")])
        self.assertEqual(kwargs["video_script"], "Os animes mudaram o cotidiano.")
        self.assertEqual(kwargs["params"].video_subject, "animes no cotidiano")
        self.assertEqual(kwargs["params"].video_language, "pt-BR")
        task = self.state.get_task(self.task_id)
        self.assertEqual(task["state"], tm.const.TASK_STATE_COMPLETE)
        self.assertEqual(task["cross_post_state"], tm.const.CROSS_POST_STATE_PENDING)

    def test_requires_configured_integration(self):
        with patch.object(tm.upload_post.upload_post_service, "is_configured", return_value=False):
            with self.assertRaises(tm.PublishError) as ctx:
                tm.publish_task(self.task_id)
        self.assertEqual(ctx.exception.code, "not_configured")

    def test_refuses_task_without_final_video(self):
        os.remove(os.path.join(self.task_path, "final-1.mp4"))
        with self.assertRaises(tm.PublishError) as ctx:
            tm.publish_task(self.task_id)
        self.assertEqual(ctx.exception.code, "no_video")

    def test_refuses_unsafe_task_id(self):
        with self.assertRaises(tm.PublishError) as ctx:
            tm.publish_task("../etc")
        self.assertEqual(ctx.exception.code, "missing_task")

    def test_refuses_while_already_publishing(self):
        future = MagicMock(spec=Future)
        future.done.return_value = False
        tm._register_cross_post_future(self.task_id, future)
        with patch.object(tm, "_schedule_cross_post") as schedule:
            with self.assertRaises(tm.PublishError) as ctx:
                tm.publish_task(self.task_id)
        self.assertEqual(ctx.exception.code, "already_publishing")
        schedule.assert_not_called()

    def test_schedule_failure_is_reported(self):
        with patch.object(tm, "_schedule_cross_post", return_value="queue is full"):
            with self.assertRaises(tm.PublishError) as ctx:
                tm.publish_task(self.task_id)
        self.assertEqual(ctx.exception.code, "schedule_failed")
        self.assertEqual(ctx.exception.detail, "queue is full")

    def test_publish_record_survives_on_disk(self):
        results = [{
            "success": True,
            "results": {"youtube": {"success": True, "url": "https://youtu.be/abc"}},
        }]
        tm._save_cross_post_record(
            self.task_id, tm.const.CROSS_POST_STATE_COMPLETE, results, None
        )
        record = tm.load_cross_post_record(self.task_id)
        self.assertEqual(record["state"], tm.const.CROSS_POST_STATE_COMPLETE)
        self.assertEqual(
            tm.published_post_urls(record["results"]),
            [("youtube", "https://youtu.be/abc")],
        )

    def test_failure_is_recorded_on_disk(self):
        self.state.update_task(self.task_id, state=tm.const.TASK_STATE_COMPLETE, progress=100)
        tm._record_cross_post_failure(self.task_id, RuntimeError("token expired"))
        record = tm.load_cross_post_record(self.task_id)
        self.assertEqual(record["state"], tm.const.CROSS_POST_STATE_FAILED)
        self.assertEqual(record["error"], "token expired")


if __name__ == "__main__":
    unittest.main()
