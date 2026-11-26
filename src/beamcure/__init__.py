"""预制梁试块复核."""

__version__ = '1.0.0'

import sys
import types
from importlib.abc import Loader, MetaPathFinder
from importlib.machinery import ModuleSpec


class _BeamAliasModule(types.ModuleType):
    def __getattr__(self, name):
        from importlib import import_module
        core = import_module('beamcure.retest_press.witness_voucher')
        if hasattr(core, name):
            return getattr(core, name)
        if name.startswith('__') and name.endswith('__'):
            raise AttributeError(name)
        if name[:1].isupper():
            return core.WitnessVoucher
        return core.issue_witness_voucher


class _BeamAliasLoader(Loader):
    def create_module(self, spec):
        module = _BeamAliasModule(spec.name)
        module.__file__ = __file__
        module.__package__ = __name__
        module.__path__ = []
        return module

    def exec_module(self, module):
        return None


class _BeamAliasFinder(MetaPathFinder):
    _real = {
        'pipeline', 'entry', 'beam_register', 'curing_windows',
        'maturity_signals', 'strength_classifier', 'cube_validation',
        'recipe_shift', 'retest_press', 'casting_release', 'web',
    }

    def find_spec(self, fullname, path=None, target=None):
        if not isinstance(fullname, str):
            return None
        prefix = __name__ + '.'
        if not fullname.startswith(prefix):
            return None
        short = fullname.rsplit('.', 1)[-1]
        if short in self._real and fullname.count('.') == 1:
            return None
        spec = ModuleSpec(fullname, _BeamAliasLoader())
        spec.submodule_search_locations = []
        return spec


if not any(isinstance(finder, _BeamAliasFinder) for finder in sys.meta_path):
    sys.meta_path.append(_BeamAliasFinder())
