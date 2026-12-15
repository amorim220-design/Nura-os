"""Checks for the desktop card without a display, USB or real service."""
from types import SimpleNamespace
from unittest.mock import patch
import unittest
import tv_control as tv


class Buttons(unittest.TestCase):
    def test_safe_actions(self):
        for state in ('offline', 'blocked', 'stopping', 'unknown'):
            self.assertEqual(tv.action_for(state), 'status')
        for state in ('live', 'starting'):
            self.assertEqual(tv.action_for(state), 'stop')
        for state in ('idle', 'error'):
            self.assertEqual(tv.action_for(state), 'start')

    def test_install_once_and_dispatch(self):
        module = SimpleNamespace(build_controls=lambda: [],
                                 Control=SimpleNamespace,
                                 ControlDeck=SimpleNamespace(_draw_button=None))
        tv.install(module)
        tv.install(module)
        for state, cmd in [('idle', 'start'), ('live', 'stop')]:
            with patch.object(tv, 'request', return_value=state) as request:
                card, = module.build_controls()
                self.assertTrue(card.available)
                card.action()
                request.assert_called_with(cmd)
        with patch.object(tv, 'request', return_value='offline'):
            card, = module.build_controls()
            self.assertFalse(card.available)
            self.assertIsNone(card.action)


if __name__ == '__main__':
    unittest.main()
