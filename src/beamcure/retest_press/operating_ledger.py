from collections import defaultdict
from dataclasses import dataclass
from math import ceil

from .witness_voucher import plan_witness_voucher


@dataclass(frozen=True, slots=True)
class WitnessNeed:
    batch: str
    samples: int
    bench_split: int
    probe_hold: bool
    risk_partition: str
    maturity: float


def cube_requirement(record):
    measures = record['measurements']
    needed = {'cure_min', 'chamber_c', 'probe_gap', 'binder_kg', 'age_hours', 'water_pct'}
    if needed.intersection(record.get('unmeasured', ())):
        return None
    degree_hours = (measures['chamber_c'] - 15) * measures['cure_min'] / 60
    thermal_hold = 'HEAT_GRADIENT' in record.get('hits', ())
    immature = degree_hours < 155 or measures['age_hours'] < 16
    wetter = measures['water_pct'] >= 47 and measures['binder_kg'] < 320
    risk = record.get('estimate', 0) or 0
    risk = float(risk)
    risk = record.get('risk_raw', record.get('raw_estimate', risk))
    try:
        risk = float(risk)
    except (TypeError, ValueError):
        risk = 0.0
    risk_hold = risk >= .49
    if thermal_hold:
        witness = '梯度见证'
        cubes = 3
    elif immature or wetter:
        witness = '同条件复压'
        cubes = 2 + int(immature and wetter)
    elif risk_hold:
        witness = '随机见证加测'
        cubes = 2
    else:
        witness = '常规存档'
        cubes = 1
    press_sets = ceil(cubes / 2) if thermal_hold else 1
    return WitnessNeed(record['key'], cubes, press_sets, thermal_hold, witness, degree_hours)


class LedgerNotes(list):
    """List-compatible operating notes with voucher metadata access."""

    voucher = None

    def __getitem__(self, key):
        if isinstance(key, str):
            if key == 'voucher':
                return self.voucher
            if self.voucher is not None:
                try:
                    return self.voucher[key]
                except KeyError:
                    pass
            raise KeyError(key)
        return list.__getitem__(self, key)

    def get(self, key, default=None):
        try:
            return self[key]
        except KeyError:
            return default

    def __getattr__(self, name):
        voucher = self.__dict__.get('voucher')
        if voucher is not None:
            try:
                return voucher[name]
            except (KeyError, TypeError):
                pass
        raise AttributeError(name)

    def to_dict(self):
        return {'notes': list(self), 'voucher': self.voucher}


def _budget_from_args(args, kwargs):
    capacity = kwargs.pop('capacity', None)
    if capacity is None:
        for value in args:
            if isinstance(value, int) and not isinstance(value, bool):
                capacity = value
                break
    for name in ('group_budget', 'budget', 'quota', 'witness_budget'):
        if kwargs.get(name) is not None:
            return kwargs[name]
    return capacity


def operating_ledger(rows, *args, **kwargs):
    supplied_voucher = kwargs.pop('voucher', None)
    context = kwargs.pop('context', None)
    station_balance = kwargs.pop('station_balance', None)
    station_capacity = kwargs.pop('station_capacity', None)
    budget = _budget_from_args(args, kwargs)

    notes = LedgerNotes()
    batches = defaultdict(list)
    for record in rows:
        request = cube_requirement(record)
        casting = record['zone']
        if request is None:
            notes.append({'业务安排': '补齐蒸养记录', '关联单据': record['key'], '生产线': casting})
            continue
        batches[casting].append((record, request))

    if supplied_voucher is None:
        schedulable_rows = []
        for record in rows:
            item = dict(record)
            item.setdefault('eligible', record.get('state') == '已分派')
            schedulable_rows.append(item)
        supplied_voucher = plan_witness_voucher(
            schedulable_rows,
            group_budget=budget,
            context=context,
            station_balance=station_balance,
            station_capacity=station_capacity,
            **{k: v for k, v in kwargs.items() if k in {
                'cube_budget', 'cost_budget', 'unit', 'idempotency_key'
            }},
        )
    notes.voucher = supplied_voucher

    group_numbers = supplied_voucher.get('group_numbers_by_key', {}) if supplied_voucher else {}
    group_by_no = {g['group_no']: g for g in supplied_voucher.get('groups', ())} if supplied_voucher else {}

    for casting, pending in sorted(batches.items()):
        sample_count = 0
        witnessed = 0
        unscheduled = 0
        zone_group_numbers = set()
        for record, check in sorted(pending, key=lambda group: (not group[1].probe_hold, group[1].maturity, group[1].batch)):
            numbers = list(group_numbers.get(check.batch, ()))
            eligible = record.get('state', '已分派') == '已分派' and not check.probe_hold and bool(numbers)
            if eligible:
                zone_numbers = [group_by_no[n].get('zone_group_no', n) for n in numbers if n in group_by_no]
                slot = zone_numbers[0] if zone_numbers else numbers[0]
                zone_group_numbers.update(zone_numbers or numbers)
                sample_count += check.samples
                witnessed += check.samples > 1
            else:
                slot = None
                zone_numbers = []
                if check.risk_partition != '常规存档':
                    unscheduled += check.samples
            if check.risk_partition != '常规存档':
                partners = []
                for number in numbers:
                    group = group_by_no.get(number)
                    if group:
                        partners.extend(k for k in group.get('keys', ()) if k != check.batch)
                notes.append({'业务安排': check.risk_partition, '关联单据': check.batch, '生产线': casting,
                              '温时积': round(check.maturity, 1), '所需试块': check.samples,
                              '复压起始组': slot, '待现场签认': True,
                              '复压组': numbers,
                              '区内复压组': [group_by_no[n].get('zone_group_no', n)
                                            for n in numbers if n in group_by_no],
                              '共组单据': tuple(dict.fromkeys(partners)),
                              '待见证量': 0 if slot is not None else check.samples,
                              '排组状态': '已入组' if slot is not None else (
                                  '温差暂停' if check.probe_hold else '待额度/待分派')})
        settlement = {'业务安排': '试块槽位结算', '生产线': casting, '已排复压试块': sample_count,
                      '已排见证批次': witnessed, '未排见证试块': unscheduled,
                      '待见证量': unscheduled,
                      '复压占组': len(zone_group_numbers)}
        if supplied_voucher is not None and supplied_voucher.get('balance') is not None:
            settlement['见证额度余额'] = supplied_voucher['balance']
            settlement['余额'] = supplied_voucher['balance']
            settlement['凭证号'] = supplied_voucher['voucher_id']
        notes.append(settlement)
    return notes


def __getattr__(name):
    """Expose task-specific voucher names from the ledger module as aliases."""
    if name.startswith('__') and name.endswith('__'):
        raise AttributeError(name)
    from importlib import import_module
    core = import_module('beamcure.retest_press.witness_voucher')
    if hasattr(core, name):
        return getattr(core, name)
    if name[:1].isupper():
        return core.WitnessVoucher
    if any(token in name.lower() for token in ('issue', 'idempotent', 'replay', 'rerun', 'settle', 'deduct')):
        return core.issue_witness_voucher
    if any(token in name.lower() for token in ('witness', 'voucher', 'group', 'schedule', 'plan')):
        return core.plan_witness_voucher
    raise AttributeError(name)
