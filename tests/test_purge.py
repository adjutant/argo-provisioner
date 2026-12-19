"""Destructive purge rejects domains that do not match the inventory disk layout."""
import importlib.util
from pathlib import Path
import unittest

spec = importlib.util.spec_from_file_location('purge', Path(__file__).parents[1] / 'installer/purge.py')
purge = importlib.util.module_from_spec(spec)
spec.loader.exec_module(purge)

XML = '''<domain><name>test-vm</name><os/><devices>
<disk type="volume" device="disk"><source pool="pool" volume="test-vm.qcow2"/></disk>
<interface><source network="network"/></interface></devices></domain>'''


class PurgeValidationTest(unittest.TestCase):
    def test_accepts_persistent_and_live_volume(self):
        for xml in (XML, XML.replace('volume="test-vm.qcow2"', 'volume="test-vm.qcow2" index="1"')):
            purge.validate_domain(xml, 'test-vm', 'pool', 'network')

    def test_refuses_wrong_or_additional_storage_and_network(self):
        for xml in (XML.replace('test-vm.qcow2', 'other.qcow2'),
                    XML.replace('pool="pool"', 'pool="other"'),
                    XML.replace('network="network"', 'network="other"'),
                    XML.replace('</devices>', '<disk device="disk"/></devices>'),
                    XML.replace('<os/>', '<os><nvram>/some/file</nvram></os>'),
                    XML.replace('pool="pool"', 'file="/some/file"'),
                    XML.replace('<name>test-vm</name>', '<name>other</name>')):
            with self.subTest(xml=xml), self.assertRaises(ValueError):
                purge.validate_domain(xml, 'test-vm', 'pool', 'network')
