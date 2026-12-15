"""Offline gates for the optional LD36 audio relay."""
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock

from chromium_audio import fresh, stop
from chromium_audio_button import action_for


class AudioTests(unittest.TestCase):
    def test_video_must_be_current(self):
        with TemporaryDirectory() as name:
            root = Path(name)
            self.assertFalse(fresh(root, 100))
            for stamp, expected in [('bad',False), ('nan',False), ('101',False),
                                    ('91',False), ('95',True)]:
                (root/'live').write_text('1 2 3 ' + stamp)
                self.assertEqual(fresh(root,100),expected)
            (root/'stop').touch()
            self.assertFalse(fresh(root,100))

    def test_stop_both(self):
        processes = [Mock(),Mock()]
        for p in processes:
            p.poll.return_value = None
        self.assertFalse(stop(processes))
        for p in processes:
            p.kill.assert_called_once()
            p.wait.assert_called_once_with(timeout=2)

    def test_button(self):
        for state, cmd in dict(blocked='status',offline='status',live='stop',idle='start').items():
            self.assertEqual(action_for(state),cmd)


if __name__ == '__main__':
    unittest.main()
