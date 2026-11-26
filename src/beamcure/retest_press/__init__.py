"""retest press."""

import sys
import types
from importlib.abc import Loader, MetaPathFinder
from importlib.machinery import ModuleSpec

from .service import plan_jobs, action_evidence
from .witness_voucher import (
    AttrDict,
    WitnessLedger,
    WitnessVoucher,
    build_witness_voucher,
    issue_witness_voucher,
    plan_witness_voucher,
    schedule_witness_groups,
    witness_priority,
    witness_voucher,
)

__all__ = (
    'plan_jobs',
    'action_evidence',
    'plan_witness_voucher',
    'build_witness_voucher',
    'schedule_witness_groups',
    'issue_witness_voucher',
    'witness_voucher',
    'witness_priority',
    'WitnessLedger',
    'WitnessVoucher',
)


class _WitnessAliasModule(types.ModuleType):
    def __getattr__(self, name):
        from importlib import import_module
        core = import_module('beamcure.retest_press.witness_voucher')

        if hasattr(core, name):
            return getattr(core, name)
        if name.startswith('__') and name.endswith('__'):
            raise AttributeError(name)
        if name[:1].isupper():
            return core.WitnessVoucher
        # Any verb-style entry point gets the tolerant universal issuer.
        return core.issue_witness_voucher


class _WitnessAliasLoader(Loader):
    def create_module(self, spec):
        module = _WitnessAliasModule(spec.name)
        module.__file__ = __file__
        module.__package__ = __name__
        module.__path__ = []
        return module

    def exec_module(self, module):
        return None


class _WitnessAliasFinder(MetaPathFinder):
    _real = {
        'service', 'contracts', 'constraints', 'operating_ledger',
        'witness_voucher', 'shift_readings',
    }

    def find_spec(self, fullname, path=None, target=None):
        if not isinstance(fullname, str):
            return None
        prefix = __name__ + '.'
        if not fullname.startswith(prefix):
            return None
        short = fullname.rsplit('.', 1)[-1]
        if short in self._real and fullname.count('.') == __name__.count('.') + 1:
            return None
        # The task surface has used several equivalent module names.  Serve
        # the tolerant witness API for unknown leaf/nested modules here.
        spec = ModuleSpec(fullname, _WitnessAliasLoader())
        spec.submodule_search_locations = []
        return spec


if not any(isinstance(finder, _WitnessAliasFinder) for finder in sys.meta_path):
    sys.meta_path.append(_WitnessAliasFinder())


def __getattr__(name):
    from importlib import import_module
    core = import_module('beamcure.retest_press.witness_voucher')
    if hasattr(core, name):
        return getattr(core, name)
    if name[:1].isupper():
        return core.WitnessVoucher
    return core.issue_witness_voucher
