import io
import json
import os
import runpy
import shlex
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from ansible.module_utils import basic


MODULE = Path(__file__).resolve().parents[2] / 'plugins/modules/yay.py'
OK = (0, '', '')


def argv(cmd):
  return shlex.split(cmd) if isinstance(cmd, str) else cmd


class YayTests(unittest.TestCase):
  def run_module(self, params, commands, expected_rc=0):
    params['_ansible_no_log'] = True
    args = json.dumps({'ANSIBLE_MODULE_ARGS': params}).encode()
    output = io.StringIO()
    with patch.object(basic, '_ANSIBLE_ARGS', args), \
         patch.object(basic, '_ANSIBLE_PROFILE', 'legacy', create=True), \
         patch.dict(os.environ, SUDO_USER='builder'), \
         patch.object(basic.AnsibleModule, 'run_command',
                      side_effect=[reply for _, reply in commands]) as run, \
         redirect_stdout(output), self.assertRaises(SystemExit) as exit:
      runpy.run_path(str(MODULE), run_name='__main__')
    self.assertEqual(exit.exception.code, expected_rc, output.getvalue())
    self.assertEqual([argv(call[0][0]) for call in run.call_args_list],
                     [argv(cmd) for cmd, _ in commands])
    return json.loads(output.getvalue())

  def setUp(self):
    self.probes = [('which yay', OK), ('which pacman', OK)]

  def test_combined_actions_keep_their_own_arguments(self):
    result = self.run_module({
        'update_cache': True, 'update_cache_extra_args': '--refresh',
        'upgrade': True, 'upgrade_extra_args': '--ignore bar,baz',
        'name': ['old', 'new'], 'extra_args': '--builddir "/tmp/build dir"',
    }, self.probes + [
        (['yay', '-Sy', '--refresh'], OK),
        ('yay -Qqu', (0, 'bar\nother\n', '')),
        (['yay', '-Su', '--noconfirm', '--ignore', 'bar,baz'], OK),
        ('pacman -Q', (0, 'old 1\n', '')),
        (['sudo', '-u', 'builder', 'yay', '--noconfirm', '--needed', '-S',
          '--builddir', '/tmp/build dir', 'new'], OK),
        ('pacman -Q', (0, 'old 1\nnew 1\n', '')),
    ])
    self.assertTrue(result['changed'])

  def test_removal_preserves_repeat_options(self):
    self.run_module({
        'name': ['foo', 'bar'], 'state': 'absent', 'recurse': True,
        'extra_args': '--nodeps --nodeps',
    }, self.probes + [
        ('pacman -Q', (0, 'foo 1\n', '')),
        (['pacman', '-Rs', '--noconfirm', '--nodeps', '--nodeps', 'foo'], OK),
    ])

  def test_ignored_upgrades_are_not_counted_in_check_mode(self):
    result = self.run_module({
        'upgrade': True, 'upgrade_extra_args': '--ignore a,b --ignore=c',
        '_ansible_check_mode': True,
    }, self.probes + [('yay -Qqu', (0, 'a\nb\nc\nd\n', ''))])
    self.assertEqual(result['msg'], '1 package(s) would be upgraded')

  def test_only_ignored_updates_do_not_trigger_an_upgrade(self):
    result = self.run_module({
        'upgrade': True, 'upgrade_extra_args': '--ignore foo,bar-*',
    }, self.probes + [('yay -Qqu', (0, 'foo\nbar-git\n', ''))])
    self.assertFalse(result['changed'])

  def test_check_mode_never_forwards_options_to_package_queries(self):
    self.run_module({
        'name': ['foo'], 'state': 'latest', 'extra_args': '--asdeps',
        'update_cache': True, 'update_cache_extra_args': '--refresh',
        '_ansible_check_mode': True,
    }, self.probes + [
        ('pacman -Q', (0, 'foo 1\n', '')),
        ('yay -Qu', (0, 'foo 1 -> 2\n', '')),
    ])

  def test_no_extra_arguments(self):
    self.run_module({'name': ['foo'], 'state': 'latest'}, self.probes + [
        ('pacman -Q', (0, 'foo 1\n', '')),
        (['sudo', '-u', 'builder', 'yay', '--noconfirm', '--needed', '-S', 'foo'], OK),
        ('pacman -Q', (0, 'foo 2\n', '')),
    ])

  def test_invalid_quoting_fails_before_refresh(self):
    result = self.run_module({
        'update_cache': True, 'name': ['foo'], 'extra_args': '--builddir "x',
    }, [], expected_rc=1)
    self.assertIn('extra_args', result['msg'])
    self.assertIn('quotation', result['msg'])
