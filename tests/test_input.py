"""Exercise local MCP requests with mock input only, never send an OS event."""
import sys
import unittest
from unittest.mock import patch,call

if sys.platform=="win32":
    from input_mcp import server as ui

@unittest.skipUnless(sys.platform=="win32","Windows input")
class Input(unittest.TestCase):
    def setUp(self):
        self.target=(1024,749)
        for name,value in dict(game=self.target,active=self.target,key_event=None,held=0,
                               scan_code=0x38,grab_frame=None,encode_frame=[]).items():
            mock=patch.object(ui,name,return_value=value)
            setattr(self,name,mock.start())
            self.addCleanup(mock.stop)

    def test_protocol(self):
        def request(name,**params):
            return ui.handle(dict(id=1,method=name,params=params))["result"]
        self.assertTrue(request("initialize")["capabilities"]["tools"])
        self.assertIn("LeftAlt",request("tools/list")["tools"][1]["inputSchema"]["properties"]["key"]["enum"])
        self.assertTrue(request("tools/call",name_="invalid")["isError"])
        self.key_event.assert_not_called()

    def test_held_modifier_rejected(self):
        self.held.side_effect=lambda key: -32768 if key==17 else 0
        with self.assertRaises(RuntimeError): ui.press(749,"F8")
        self.key_event.assert_not_called()

    def test_unobserved_global_key_is_not_reported_as_success(self):
        msg=dict(id=2,method="tools/call",params=dict(name="press",arguments=dict(pid=749,key="Q",ms=30)))
        result=ui.handle(msg)["result"]
        self.assertTrue(result["isError"])
        self.assertIn('"observed": false',result["content"][0]["text"])
        self.assertEqual(self.key_event.call_args_list,[call(0x38,False),call(0x38,True)])
        self.key_event.reset_mock()
        self.held.side_effect=lambda vk: -32768 if vk==ord("Q") and self.key_event.called else 0
        self.assertFalse(ui.handle(msg)["result"].get("isError",False))
        self.assertEqual(self.key_event.call_count,2)

    def test_lost_focus(self):
        self.active.side_effect=[self.target,(1025,882)]
        reply=ui.press(749,"LeftAlt",400)
        self.assertIn('"focusLost": true',reply[0]["text"])
        self.assertEqual(self.key_event.call_args_list,[call(0x38,False),call(0x38,True)])
        self.grab_frame.assert_not_called()

    def test_left_alt_capture_exception_releases(self):
        self.held.side_effect=lambda key: -32768 if self.key_event.called and key==0xa4 else 0
        self.grab_frame.side_effect=RuntimeError("occluded")
        with self.assertRaisesRegex(RuntimeError,"occluded"): ui.press(749,"LeftAlt",500)
        self.assertEqual(self.key_event.call_args_list,[call(0x38,False),call(0x38,True)])
        self.grab_frame.assert_called_once_with(749)

    def test_invalid_keys_and_duration(self):
        for k,t in [("F4",100),("F8",-1),("LeftAlt",9999),("F8",True)]:
            with self.assertRaises(ValueError): ui.press(749,k,t)
        self.key_event.assert_not_called()

