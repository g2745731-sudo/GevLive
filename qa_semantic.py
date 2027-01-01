"""Protocol-level regression: text only, no screen, no native input, no real/model network."""
import json, threading, unittest
from unittest.mock import patch
import model_adapter as m
import semantic_adapter as s
import warm_local as w
B=[{"id":"c1","kind":"button","label":"Open","bbox":[.02,.03,.1,.2],"value":"PRIVATE-DATA"},
   {"id":"c2","kind":"button","label":"Save","bbox":[.42,.5,.7,.8]},
   {"id":"c3","kind":"edit","label":"Sensitive-Entry","bbox":[.25,.2,.3,.5],"is_password":True}]
class Test(unittest.TestCase):
 def test_warm(self):
  def call(guide,q,image,t,e,schema=None):
   self.assertIsNone(image);self.assertNotIn("PRIVATE-DATA",q);self.assertNotIn("Sensitive-Entry",q)
   self.assertNotIn("image_url",q);self.assertIn("Save",q)
   self.assertEqual(set(schema["anyOf"][0]["properties"]["id"]["enum"]),{"c1","c2"})
   return '{"action":"point","id":"c2","note":"Save"}'
  with patch.object(s,"_kit",return_value=True),patch.object(w,"request",side_effect=call):
   r=m.suggest_semantic("","Сохранить",B,plugin="selected")
   self.assertEqual(r,{"action":"point","id":"c2","note":"Save"});self.assertNotIn("x",r)
 def test_ollama(self):
  def rpc(path,data=None,timeout=None):
   if path=="/api/tags":return {"models":[{"name":"vision:local","size":9_000_000},{"name":"secret:cloud","size":9_000_000}]}
   if path=="/api/show":return {"details":{"format":"gguf"},"capabilities":["completion"]}
   if path=="/api/chat":
    self.assertNotIn('"images"',json.dumps(data));self.assertNotIn('"image_url"',json.dumps(data))
    self.assertNotIn("PRIVATE-DATA",json.dumps(data));return {"done":True,"message":{"content":'{"action":"wait","note":"no target"}'}}
   self.fail(path)
  with patch.object(m,"_rpc",side_effect=rpc):
   self.assertEqual(m.discover_semantic_models(),["vision:local"])
   self.assertEqual(m.suggest_semantic("vision:local","find",B)["action"],"wait")
   with self.assertRaises(m.AdapterError):m.suggest_semantic("wrong:cloud","find",B)
 def test_rejected(self):
  for raw in ['{"action":"point","id":"c9","note":"x"}','{"action":"point","id":"c1","x":0.5,"note":"x"}','{"action":"click","id":"c1","note":"x"}','{"action":"point","id":"c2","id":"c1","note":"x"}']:
   with self.assertRaises(m.AdapterError):s._parse(raw,{"c1"})
  ev=threading.Event();ev.set()
  with self.assertRaises(m.AdapterError):m.suggest_semantic("","test",B,cancel_event=ev)
  self.assertEqual(m.suggest_semantic("","test",[])["action"],"wait")
if __name__=="__main__":unittest.main()
