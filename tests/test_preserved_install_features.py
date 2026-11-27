"""Verify installed shell and headphone features survive the scheduler upgrade."""
import asyncio
import json
import unittest
from unity_automation.catalog import ACTION_BY_ID
from unity_automation.script import parse, ScriptResult
from unity_automation.workflow import from_source, to_source
from unity_automation.service import Actions
from unity_automation.headphones import HeadphoneHandoff

class PreservedFeatures(unittest.IsolatedAsyncioTestCase):
    async def test_linux_shell_execution_and_library_actions_coexist(self):
        for key in ('linux-shell', 'android-shell', 'headphone-handoff', 'script', 'close'):
            self.assertIn(key, ACTION_BY_ID)
        source = 'when manual\ndo shell ' + json.dumps({'interpreter':'sh','script':'printf upgrade-ok','timeout':5})
        program = parse(to_source(from_source(source,'routine'),'routine'))
        result = await Actions(None,None,False)(program.steps[0].action)
        self.assertIsInstance(result, ScriptResult)
        self.assertEqual(result.exit_code,0)
        self.assertEqual(result.stdout,'upgrade-ok')

    async def test_android_shell_and_headphones_roundtrip(self):
        phone, headset, laptop = 'a'*32, 'b'*32, 'c'*32
        source = f'when manual\ndo headphones {json.dumps({"phone":phone,"phone_headset":headset,"laptop_headset":laptop})}\ndo unity "{phone}" shell run {json.dumps({"script":"id","privilege":"app","timeout":5})}'
        program = parse(to_source(from_source(source,'routine'),'routine'))
        self.assertEqual(program.steps[0].action.kind, 'headphones')
        self.assertEqual(program.steps[0].action.device,phone)
        self.assertEqual(program.steps[1].action.feature,'shell')
        self.assertEqual(program.steps[1].action.payload['privilege'],'app')
