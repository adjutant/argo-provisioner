"""Boot image copies must not inherit the source's backing chain or host paths."""
import importlib.util
from pathlib import Path
import unittest
import tempfile
from unittest.mock import patch
import xml.etree.ElementTree as ET

spec = importlib.util.spec_from_file_location('image', Path(__file__).parents[1] / 'installer/image.py')
image = importlib.util.module_from_spec(spec)
spec.loader.exec_module(image)


class ImageTest(unittest.TestCase):
    def test_independent_qcow2_destination(self):
        source = '''<volume><name>source</name><capacity unit="bytes">79456894976</capacity>
        <target><path>/source/disk.qcow2</path><format type="qcow2"/></target>
        <backingStore><path>/source/base.qcow2</path><format type="qcow2"/></backingStore></volume>'''
        root = ET.fromstring(image.image_xml('boot-image.qcow2', source))
        self.assertEqual(root.findtext('name'), 'boot-image.qcow2')
        self.assertEqual(root.findtext('capacity'), '79456894976')
        self.assertEqual(root.find('./target/format').get('type'), 'qcow2')
        self.assertIsNone(root.find('backingStore'))
        self.assertIsNone(root.find('./target/path'))

    def test_refuses_unexpected_format(self):
        with self.assertRaises(ValueError):
            image.image_xml('image.qcow2', '<volume><capacity>1</capacity><target><format type="raw"/></target></volume>')

    def test_complete_copy_restarts_guest_without_redefining_disk(self):
        name = 'archlinux-core-01'
        domain = f'<domain><devices><disk device="disk"><source pool="vmpool01" volume="{name}.qcow2"/></disk></devices></domain>'
        volume = '<volume><capacity unit="bytes">1024</capacity><target><path>/images/copy.qcow2</path><format type="qcow2"/></target></volume>'
        state = 'running'
        calls = []

        def virsh(*args):
            nonlocal state
            self.assertEqual(args[:3], ('virsh', '-c', 'qemu:///system'))
            action = args[3:]
            calls.append(action)
            if action[0] == 'pool-list':
                return 'vmpool01\nsnapshot'
            if action[0] == 'dumpxml':
                return domain
            if action[0] == 'domstate':
                return state
            if action[0] == 'vol-list':
                self.assertEqual(action, ('vol-list', 'snapshot'))
                return ' Name Path\n-----------\n'
            if action[0] == 'vol-dumpxml':
                return volume
            if action[0] == 'shutdown':
                state = 'shut off'
                return ''
            if action[0] == 'start':
                state = 'running'
                return ''
            if action[0] == 'vol-create-from':
                self.assertEqual(action[-2:], ('--inputpool', 'vmpool01'))
                return ''
            self.fail(f'Unexpected command: {action}')

        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / 'manifest'
            argv = ['image.py', '--uri', 'qemu:///system', '--pool', 'snapshot',
                    '--output', str(output), '--label', 'test', name]
            with patch('sys.argv', argv), patch.object(image, 'run', side_effect=virsh):
                image.main()
            self.assertTrue((output / (name + '.json')).is_file())
        self.assertEqual(state, 'running')
        self.assertFalse(any(call[0] == 'define' for call in calls))
