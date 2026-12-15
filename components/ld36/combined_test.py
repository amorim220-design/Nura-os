"""No device, network, display or capture needed."""
import unittest
from unittest.mock import patch, Mock
from screen_adaptive import Cadence
from tv_combined import Combined
import audio_reconnect as audio


class CombinedTest(unittest.TestCase):
    def setUp(self):
        self.v, self.a = 'idle', 'blocked'
        self.log = []
        def video(cmd):
            if cmd != 'status':
                self.log.append('video '+cmd)
                self.v = 'starting' if cmd=='start' else 'stopping'
            return self.v
        def sound(cmd):
            if cmd != 'status':
                self.log.append('sound '+cmd)
                self.a = 'starting' if cmd=='start' else 'idle'
            return self.a
        self.ui = Combined(video,sound)

    def test_video_then_audio(self):
        self.assertEqual(self.ui.request('start'),'starting')
        self.assertEqual(self.ui.request(),'starting')
        self.v,self.a = 'live','idle'
        self.assertEqual(self.ui.request(),'starting')
        self.a = 'live'
        self.assertEqual(self.ui.request(),'both')
        self.ui.request('stop')
        self.assertEqual(self.log,['video start','sound start','sound stop','video stop'])

    def test_video_only(self):
        self.v,self.a='live','idle'
        self.assertEqual(self.ui.request(),'audio')
        self.assertFalse(self.log)
        self.ui.request('sound')
        self.ui.request('stop')
        self.assertEqual(self.log,['sound start','sound stop'])

    def test_cancel_pending(self):
        self.ui.request('start')
        self.ui.request('stop')
        self.v,self.a='live','idle'
        self.ui.request()
        self.assertNotIn('sound start',self.log)

    def test_expired_or_lost(self):
        self.ui.request('start')
        self.ui.until=1
        self.v,self.a='live','idle'
        self.ui.request()
        self.assertNotIn('sound start',self.log)
        self.a='offline'
        self.assertEqual(self.ui.request('sound'),'offline')

    def test_cadence(self):
        c=Cadence()
        for sample,fps in [((0,0),6),((100,5),6),((200,11),4),((300,26),4),
                           ((400,60),4),((500,100),4),((600,145),6)]:
            c.update(sample)
            self.assertEqual(c.fps,fps)

    @patch('audio_reconnect.run')
    @patch('audio_reconnect.Path.read_text',return_value='unknown')
    def test_invalid_receiver(self,read,cmd):
        self.assertFalse(audio.connect())
        cmd.assert_not_called()

    @patch.dict('os.environ',{'ALSA_CONFIG_PATH':'mock','DBUS_SYSTEM_BUS_ADDRESS':'mock'})
    @patch('audio_reconnect.run',return_value='')
    @patch('audio_reconnect.Path.read_text',return_value=':'.join(['AA']*6))
    def test_missing_receiver(self,read,cmd):
        self.assertFalse(audio.connect())
        for call in cmd.call_args_list:
            self.assertNotIn('pair',call.args)
            self.assertNotIn('connect',call.args)


if __name__=='__main__':
    unittest.main()
