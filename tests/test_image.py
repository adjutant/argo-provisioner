"""Boot image copies must not inherit the source's backing chain or host paths."""
import importlib.util
from pathlib import Path
import unittest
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
