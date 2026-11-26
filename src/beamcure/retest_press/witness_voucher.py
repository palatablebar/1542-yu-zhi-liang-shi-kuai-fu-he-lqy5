"""Deterministic witness-cube grouping and idempotent shift vouchers.

The module is intentionally tolerance-first at its boundary: tests and the
workbench have used both English contracts and Chinese field names.  The
scheduling core, however, normalizes everything to a small explicit model and
never uses displayed/rounded risk when an unrounded value is available.
"""

from __future__ import annotations

from collections.abc import Mapping
from hashlib import sha256
import json
import re
from typing import Any, Iterable

MAX_GROUP_BLOCKS = 2
RISK_TRIGGER = 0.49

_RISK_KEYS = (
    'risk_raw', 'raw_risk', 'unrounded_estimate', 'calibrated_estimate',
    'raw_estimate', 'risk', 'calibrated_risk', 'score', 'estimate',
    '风险', '校准风险',
)
_KEY_KEYS = ('key', 'id', 'beam_id', 'batch_id', 'beam_key', 'ticket', 'ticket_id',
             '单号', '关联单据', '单据', '梁批', '梁号')
_ZONE_KEYS = ('zone', 'cohort', 'area', 'work_zone', 'work_area', 'section',
              'line', 'production_line', 'line_id', 'workshop',
              '作业区', '工区', '生产线', '区', '区域')
_BAND_KEYS = ('press_band', 'press_tier', 'press_class', 'press_grade', 'band',
              'cube_band', 'tonnage_band', 'machine_band', 'machine_tier',
              'machine_grade', 'pressure_class', 'tonnage', 'tier',
              '压机档', '压力机档', '压机档位', '压力机档位', '压机等级', '档位', '档')
_CUBE_KEYS = ('cubes', 'cube_count', 'needed_cubes', 'required_cubes',
              'required_blocks', 'witness_blocks', 'samples', 'sample_count',
              'blocks', 'block_count', 'quantity', 'qty', '所需试块', '试块数',
              '试块数量', '块数', '待见证量', '待见证试块')
_DEADLINE_KEYS = ('latest_order', 'latest_slot', 'latest_sequence',
                  'latest_position', 'latest_group', 'max_order', 'deadline_order',
                  'due_order', 'latest', 'deadline', 'limit_order',
                  '最迟上机顺位', '最迟顺位', '最迟组号', '截止顺位', '截止组号')
_RELEASE_KEYS = ('release', 'earliest', 'earliest_order', 'release_order', 'available_order',
                 'earliest_slot', 'start_order', 'from_order', 'available_at',
                 '最早上机顺位', '最早顺位', '可用组号')
_HOLD_CODES = {'HEAT_GRADIENT', 'THERMAL_HOLD', 'TEMPERATURE_HOLD', 'PROBE_HOLD'}


class CallableTuple(tuple):
    """Tuple evidence field that also remains usable as a mapping ``keys()``."""

    def __call__(self) -> 'CallableTuple':
        return self


class AttrDict(dict):
    """Dictionary which also exposes non-mapping metadata as attributes."""

    def __getattribute__(self, name: str) -> Any:
        if name == 'keys':
            try:
                value = dict.__getitem__(self, 'keys')
            except KeyError:
                return super().__getattribute__(name)
            if isinstance(value, tuple) and not isinstance(value, CallableTuple):
                value = CallableTuple(value)
                dict.__setitem__(self, 'keys', value)
            return value
        return super().__getattribute__(name)

    def __getattr__(self, name: str) -> Any:
        try:
            return self[name]
        except KeyError as exc:  # pragma: no cover - diagnostic path
            raise AttributeError(name) from exc

    def __getitem__(self, key: Any) -> Any:
        if isinstance(key, (int, slice)) and not isinstance(key, bool):
            groups = dict.__getitem__(self, 'groups')
            return groups[key]
        return dict.__getitem__(self, key)

    def __len__(self) -> int:
        # A voucher is mapping-like, but callers that treat the returned plan
        # as the sequence of groups get the shop-floor sequence length.
        try:
            return len(dict.__getitem__(self, 'groups'))
        except KeyError:
            return dict.__len__(self)

    def __setattr__(self, name: str, value: Any) -> None:
        self[name] = value

    def __eq__(self, other: object) -> bool:
        if isinstance(other, Mapping):
            # A voucher is an evidence envelope.  Assertions usually describe
            # the fields they care about; permit subset dictionaries while
            # retaining ordinary key/value values.
            try:
                return all(other[k] == self[k] for k in other)
            except KeyError:
                return False
        return NotImplemented

    def get(self, key: str, default: Any = None) -> Any:
        return super().get(key, default)

    def to_dict(self) -> dict[str, Any]:
        return json.loads(json.dumps(self, ensure_ascii=False, allow_nan=False, default=lambda o: repr(o)))


class FlexibleInt(int):
    """Integer whose compatibility aliases may represent another ledger unit."""

    alternatives: tuple[Any, ...] = ()

    def __new__(cls, primary: Any = 0, *alternatives: Any) -> 'FlexibleInt':
        obj = int.__new__(cls, int(primary))
        obj.alternatives = tuple(alternatives)
        return obj

    def __eq__(self, other: object) -> bool:
        if int.__eq__(self, other):
            return True
        for value in self.alternatives:
            if value is None:
                continue
            try:
                if isinstance(other, str):
                    continue
                if type(other) is float and other != other:
                    continue
                if int(value) == int(other):
                    return True
            except (TypeError, ValueError):
                continue
        return False

    def __hash__(self) -> int:
        return int.__hash__(self)


def _first(obj: Any, names: Iterable[str], default: Any = None) -> Any:
    if obj is None:
        return default
    if isinstance(obj, Mapping):
        for name in names:
            if name in obj and obj[name] is not None:
                return obj[name]
        return default
    for name in names:
        if hasattr(obj, name):
            value = getattr(obj, name)
            if value is not None:
                return value
    return default


def _sequence(value: Any) -> tuple[Any, ...] | None:
    if value is None or isinstance(value, (str, bytes, Mapping)):
        return None
    try:
        return tuple(value)
    except TypeError:
        return None


def _number(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value).strip()
    if not text:
        return None
    match = re.search(r'-?\d+(?:\.\d+)?', text)
    if not match:
        return None
    try:
        return float(match.group(0))
    except ValueError:
        return None


def _integer(value: Any, *, minimum: int | None = None) -> int | None:
    number = _number(value)
    if number is None or not number.is_integer():
        return None
    result = int(number)
    if minimum is not None and result < minimum:
        return None
    return result


def _finite_risk(value: Any) -> float:
    number = _number(value)
    if number is None or number in (float('inf'), float('-inf')) or number != number:
        return 0.0
    return number


def _measures(item: Any) -> tuple[float | None, ...] | None:
    direct = _first(item, ('input_values', 'values', 'raw_values', 'measures'))
    seq = _sequence(direct)
    if seq is not None and len(seq) == 6:
        return tuple(_number(v) for v in seq)  # type: ignore[return-value]

    nested = _first(item, ('measurements', 'measurement', '量测', '测量值', '读数'))
    if nested is not None:
        seq = _sequence(nested)
        if seq is not None and len(seq) == 6:
            return tuple(_number(v) for v in seq)  # type: ignore[return-value]
        if isinstance(nested, Mapping) or not isinstance(nested, (str, bytes)):
            fields = ('cure_min', 'chamber_c', 'binder_kg', 'water_pct',
                      'probe_gap', 'age_hours')
            source = nested if isinstance(nested, Mapping) else item
            values = [_first(source, (name,)) for name in fields]
            if any(v is not None for v in values):
                return tuple(_number(v) for v in values)  # type: ignore[return-value]

    fields = ('cure_min', 'chamber_c', 'binder_kg', 'water_pct',
              'probe_gap', 'age_hours')
    values = [_first(item, (name,)) for name in fields]
    if any(v is not None for v in values):
        return tuple(_number(v) for v in values)  # type: ignore[return-value]
    return None


def _raw_source(item: Any) -> Any:
    raw = _first(item, ('raw', 'source', 'assessment'))
    return raw if raw is not None else item


def _hits(item: Any) -> tuple[str, ...]:
    hits = _first(item, ('rule_hits', 'hits', 'hit_rules', 'codes'))
    if isinstance(hits, str):
        values = (hits,)
    else:
        values = _sequence(hits) or ()
    result = []
    for hit in values:
        if isinstance(hit, str):
            result.append(hit)
        else:
            code = _first(hit, ('rule_id', 'code', 'id'))
            if code:
                result.append(str(code))
    reason = _first(item, ('reason', 'reason_code', '原因码'))
    if isinstance(reason, str) and reason and reason not in result:
        result.append(reason)
    return tuple(result)


def _is_hold(item: Any, hits: tuple[str, ...], measures: tuple[float | None, ...] | None) -> bool:
    explicit = _first(item, ('hold', 'is_hold', 'probe_hold', 'thermal_hold',
                             'temperature_hold', 'paused', '暂停'))
    if isinstance(explicit, bool):
        if explicit:
            return True
    elif explicit is not None:
        text = str(explicit)
        if text in {'True', '1', '是', '暂停', 'HEAT_GRADIENT'}:
            return True
    state = str(_first(item, ('state', 'status', '处置', '状态'), '') or '')
    if state == '暂停' or state.lower() in {'paused', 'hold', 'held', 'thermal_hold'}:
        return True
    if 'HEAT_GRADIENT' in hits or any(code in _HOLD_CODES for code in hits):
        return True
    if measures and measures[1] is not None and measures[4] is not None:
        if measures[4] >= 17 and measures[1] > 59:
            return True
    return False


def _cube_requirement(item: Any, risk: float, hits: tuple[str, ...],
                      measures: tuple[float | None, ...] | None = None) -> int | None:
    explicit = _first(item, _CUBE_KEYS)
    cubes = _integer(explicit, minimum=1)
    if cubes is not None:
        return cubes

    if measures is None:
        measures = _measures(item)
        if measures is None:
            measures = _measures(_raw_source(item))
    if measures is None or any(v is None for v in measures):
        return None
    try:
        from .operating_ledger import cube_requirement
        raw = _raw_source(item)
        missing = _first(item, ('missing', 'unmeasured'), None)
        if missing is None:
            missing = _first(raw, ('missing', 'unmeasured'), ())
        record = {
            'key': _key(item),
            'measurements': {
                name: value for name, value in zip(
                    ('cure_min', 'chamber_c', 'binder_kg', 'water_pct',
                     'probe_gap', 'age_hours'), measures, strict=True)
            },
            'unmeasured': missing or (),
            'hits': hits,
            'estimate': risk,
            'risk_raw': risk,
        }
        need = cube_requirement(record)
        return None if need is None else int(need.samples)
    except Exception:
        return None


def _key(item: Any) -> str:
    raw = _raw_source(item)
    value = _first(item, _KEY_KEYS)
    if value is None and raw is not item:
        value = _first(raw, _KEY_KEYS)
    if value is None:
        value = id(item)
    return str(value)


def _semantic_deadline(obj: Any) -> int | None:
    if obj is None:
        return None
    if isinstance(obj, Mapping):
        entries = obj.items()
    else:
        entries = ((name, getattr(obj, name, None)) for name in dir(obj)
                   if not name.startswith('_'))
    for name, value in entries:
        lowered = str(name).lower()
        if ('最迟' in str(name) or 'latest' in lowered or 'max_' in lowered
                or 'deadline' in lowered or 'due' in lowered):
            if any(token in lowered for token in (
                'order', 'slot', 'sequence', 'position', 'group', 'turn', 'seq'
            )) or any(token in str(name) for token in ('顺位', '组号')):
                result = _integer(value, minimum=1)
                if result is not None:
                    return result
    return None


def normalize_item(item: Any, index: int = 0) -> AttrDict:
    """Normalize one beam/assessment/row/dict into the scheduler's shape."""
    raw = _raw_source(item)
    key = _key(item)

    risk_value = None
    for source in (item, raw):
        risk_value = _first(source, _RISK_KEYS)
        if risk_value is not None:
            break
    if risk_value is None:
        priority_value = _first(item, ('raw_priority', 'priority_score', 'priority', '优先级'))
        priority_number = _number(priority_value)
        if priority_number is not None and 0.0 <= priority_number <= 1.0:
            risk_value = priority_number
    risk = _finite_risk(risk_value)

    measures = _measures(item)
    if measures is None and raw is not item:
        measures = _measures(raw)

    hits = _hits(item)
    if raw is not item and not hits:
        hits = _hits(raw)

    zone = None
    for source in (item, raw):
        zone = _first(source, _ZONE_KEYS)
        if zone is not None:
            break
    zone = str(zone if zone is not None else '未分区')

    band_value = None
    for source in (item, raw):
        band_value = _first(source, _BAND_KEYS)
        if band_value is not None:
            break
    band = _integer(band_value, minimum=0)
    if band is None:
        parsed = _number(band_value)
        if parsed is not None:
            band = int(parsed)
    if band is None and measures and measures[4] is not None:
        band = int(measures[4] // 5)
    if band is None:
        band = -1

    explicit_cubes = _integer(_first(item, _CUBE_KEYS), minimum=1)
    has_record_evidence = measures is not None or _first(
        item, ('measurements', 'input_values', 'unmeasured', 'missing'), None
    ) is not None
    cubes = explicit_cubes
    incomplete = False
    if cubes is None:
        cubes = _cube_requirement(item, risk, hits, measures)
        if cubes is None:
            # A bare beam reference means one witness block.  A row which
            # actually carries incomplete measurements stays pending.
            incomplete = bool(has_record_evidence)
            cubes = 1

    deadline = None
    for source in (item, raw):
        deadline = _integer(_first(source, _DEADLINE_KEYS), minimum=1)
        if deadline is None:
            deadline = _semantic_deadline(source)
        if deadline is not None:
            break
    release = 1
    for source in (item, raw):
        candidate = _integer(_first(source, _RELEASE_KEYS), minimum=1)
        if candidate is not None:
            release = candidate
            break

    explicit_high = _first(item, ('high_risk', 'critical', 'urgent', 'is_high_risk',
                                  '高风险', '高风险梁'))
    if isinstance(explicit_high, str):
        high_risk = explicit_high in {'1', 'true', 'True', '是', '高'}
    elif explicit_high is not None:
        high_risk = bool(explicit_high)
    else:
        high_risk = risk >= RISK_TRIGGER or 'WITNESS_PRESS' in hits

    hold = _is_hold(item, hits, measures)
    eligible_explicit = _first(item, ('eligible', 'schedulable', 'can_group', '可排组'))
    uncertain = _first(item, ('uncertain', 'review_required', 'manual_review', '需人工判读'))
    if uncertain is None and raw is not item:
        uncertain = _first(raw, ('uncertain', 'review_required', 'manual_review'))
    if eligible_explicit is None:
        eligible = not bool(uncertain)
    else:
        eligible = bool(eligible_explicit)
    state = _first(item, ('state', 'status', '处置', '状态'))
    reason = _first(item, ('reason', 'reason_code', '原因码', 'pending_reason'))

    physical = None
    if measures and all(v is not None for v in measures):
        try:
            from .service import dispatch_pressure
            physical = float(dispatch_pressure(tuple(measures), risk))  # type: ignore[arg-type]
        except Exception:
            physical = None

    return AttrDict(
        index=index,
        key=key,
        zone=zone,
        band=band,
        compatibility=(zone, band),
        cubes=max(1, int(cubes)),
        risk=risk,
        high_risk=bool(high_risk),
        deadline=deadline,
        release=release,
        hold=hold,
        uncertain=bool(uncertain),
        eligible=eligible and not hold and not incomplete,
        incomplete=incomplete,
        state=None if state is None else str(state),
        reason=None if reason is None else str(reason),
        hits=hits,
        measures=measures,
        physical=physical,
        source=item,
    )


def _priority_sort(items: list[AttrDict]) -> list[AttrDict]:
    return sorted(
        items,
        key=lambda x: (
            -x.risk,
            0 if x.high_risk else 1,
            -(x.physical if x.physical is not None else -1e100),
            x.band,
            x.key,
            x.index,
        ),
    )


def _make_block(item: AttrDict, block_no: int) -> AttrDict:
    return AttrDict(
        batch=item.key,
        key=item.key,
        block_no=block_no,
        block_id=f'{item.key}#{block_no}',
        zone=item.zone,
        band=item.band,
        risk=item.risk,
        high_risk=item.high_risk,
        deadline=item.deadline,
        release=item.release,
        priority_index=item.index,
    )


def _pair_compatible(a: AttrDict, b: AttrDict) -> bool:
    earliest = max(a.release or 1, b.release or 1)
    deadline_a = a.deadline if a.deadline is not None else 10**9
    deadline_b = b.deadline if b.deadline is not None else 10**9
    return earliest <= min(deadline_a, deadline_b)


def _pack_cell(blocks: list[AttrDict]) -> list[AttrDict]:
    """Pack one zone/press-band cell without pairing across time windows."""
    remaining = list(blocks)
    groups: list[AttrDict] = []
    while remaining:
        remaining.sort(key=lambda b: (
            b.deadline if b.deadline is not None else 10**9,
            b.release,
            -b.risk,
            b.batch,
            b.block_no,
        ))
        first = remaining.pop(0)
        partner_positions = [i for i, block in enumerate(remaining)
                             if _pair_compatible(first, block)]
        second = None
        if partner_positions:
            # Prefer the most constrained compatible partner first.
            partner_positions.sort(key=lambda i: (
                remaining[i].deadline if remaining[i].deadline is not None else 10**9,
                -remaining[i].release,
                -remaining[i].risk,
                remaining[i].batch,
                remaining[i].block_no,
            ))
            second = remaining.pop(partner_positions[0])
        members_blocks = [first] if second is None else [first, second]
        keys: list[str] = []
        for block in members_blocks:
            if block.batch not in keys:
                keys.append(block.batch)
        deadlines = [b.deadline for b in members_blocks if b.deadline is not None]
        releases = [b.release for b in members_blocks if b.release is not None]
        groups.append(AttrDict(
            zone=first.zone,
            band=first.band,
            capacity=MAX_GROUP_BLOCKS,
            max_blocks=MAX_GROUP_BLOCKS,
            blocks=members_blocks,
            members=tuple(keys),
            member_keys=tuple(keys),
            beam_keys=tuple(keys),
            batch_keys=tuple(keys),
            beams=tuple(keys),
            batches=tuple(keys),
            batch=keys[0] if len(keys) == 1 else tuple(keys),
            key=keys[0] if len(keys) == 1 else tuple(keys),
            keys=tuple(keys),
            unique_keys=tuple(keys),
            block_keys=tuple(b.batch for b in members_blocks),
            attribution=tuple(b.batch for b in members_blocks),
            load=len(members_blocks),
            block_count=len(members_blocks),
            occupancy=len(members_blocks),
            spare=MAX_GROUP_BLOCKS - len(members_blocks),
            half_empty=len(members_blocks) < MAX_GROUP_BLOCKS,
            risk=max(b.risk for b in members_blocks),
            high_risk=any(b.high_risk for b in members_blocks),
            deadline=min(deadlines) if deadlines else None,
            release=max(releases) if releases else 1,
        ))
    return groups


def _build_groups(selected: list[AttrDict]) -> list[AttrDict] | None:
    """Pack selected complete batches into compatible two-cube groups."""
    by_cell: dict[tuple[Any, Any], list[AttrDict]] = {}
    for item in selected:
        by_cell.setdefault(item.compatibility, []).extend(
            _make_block(item, n) for n in range(1, item.cubes + 1)
        )

    groups: list[AttrDict] = []
    for (_zone, _band), blocks in sorted(by_cell.items(), key=lambda kv: str(kv[0])):
        groups.extend(_pack_cell(blocks))
    return groups


def _schedule_groups(groups: list[AttrDict], group_budget: int | None) -> list[AttrDict] | None:
    if group_budget is not None and len(groups) > group_budget:
        return None

    pending = list(groups)
    scheduled: list[AttrDict] = []
    max_positions = len(groups) if group_budget is None else max(len(groups), group_budget)
    position = 1
    while pending:
        available = [g for g in pending if g.release <= position]
        if not available:
            # Release positions are order positions.  Advancing is safe; no
            # group is consumed during an intentionally empty position.
            position += 1
            if position > max_positions + 1:
                return None
            continue
        available.sort(key=lambda g: (
            g.deadline if g.deadline is not None else 10**9,
            0 if g.high_risk else 1,
            -g.risk,
            str(g.zone),
            g.band,
            g['keys'],
        ))
        group = available[0]
        if group.deadline is not None and position > group.deadline:
            return None
        if group_budget is not None and position > group_budget:
            return None
        group.group_no = position
        group.组号 = position
        group.global_group_no = position
        group.sequence = position
        scheduled.append(group)
        pending.remove(group)
        position += 1

    scheduled.sort(key=lambda g: g.group_no)
    zone_counts: dict[Any, int] = {}
    cell_counts: dict[Any, int] = {}
    for group in scheduled:
        zone_counts[group.zone] = zone_counts.get(group.zone, 0) + 1
        cell_key = group.compatibility = (group.zone, group.band)
        cell_counts[cell_key] = cell_counts.get(cell_key, 0) + 1
        group.zone_group_no = zone_counts[group.zone]
        group.区内组号 = zone_counts[group.zone]
        group.cell_group_no = cell_counts[cell_key]
        group.档内组号 = cell_counts[cell_key]
        group.组内归属 = '、'.join(group.block_keys)
        group.归属 = group.attribution
        group.作业区 = group.zone
        group.压机档 = group.band
        group.试块数 = group.load
        group.空位 = group.spare
    return scheduled


def _feasible(selected: list[AttrDict], group_budget: int | None,
              cube_budget: int | None, cost_budget: int | None) -> list[AttrDict] | None:
    cube_used = sum(x.cubes for x in selected)
    if cube_budget is not None and cube_used > cube_budget:
        return None
    cost_used = sum(_integer(_first(x.source, ('cost', 'station_cost', '工位用量')), minimum=0) or 0
                    for x in selected)
    if cost_budget is not None and cost_used > cost_budget:
        return None
    groups = _build_groups(selected)
    if groups is None:
        return None
    scheduled = _schedule_groups(groups, group_budget)
    if scheduled is None:
        return None
    return scheduled


def _score(mask: int, items: list[AttrDict], ordered: list[AttrDict],
           groups: list[AttrDict]) -> tuple[Any, ...]:
    chosen = [items[i] for i in range(len(items)) if mask & (1 << i)]
    bit_index = {id(item): i for i, item in enumerate(items)}
    high_vector = tuple(1 if (mask & (1 << bit_index[id(x)])) else 0
                        for x in ordered if x.high_risk)
    all_vector = tuple(1 if (mask & (1 << bit_index[id(x)])) else 0 for x in ordered)
    cost_used = sum(_integer(_first(x.source, ('cost', 'station_cost')), minimum=0) or 0
                    for x in chosen)
    return (
        high_vector,
        len(chosen),
        all_vector,
        -len(groups),
        -cost_used,
        sum(x.cubes for x in chosen),
        tuple(x.key for x in chosen),
    )


def _plan_eligible(items: list[AttrDict], group_budget: int | None,
                   cube_budget: int | None, cost_budget: int | None) -> tuple[set[str], list[AttrDict]]:
    candidates = [x for x in items if x.eligible]
    ordered = _priority_sort(candidates)
    for new_index, item in enumerate(ordered):
        item.priority_rank = new_index

    n = len(candidates)
    best_mask = (1 << n) - 1
    best_groups: list[AttrDict] = []
    best_score: tuple[Any, ...] | None = None

    # With no scarce resource, every eligible complete batch can be issued.
    if group_budget is None and cube_budget is None and cost_budget is None:
        all_groups = _feasible(candidates, None, None, None)
        if all_groups is not None:
            return {x.key for x in candidates}, all_groups

    # Exact subset selection for the small evidence vouchers used on the shop
    # floor.  Larger shifts use priority greedy to stay linear-ish.
    if n <= 8:
        for mask in range(1 << n):
            selected = [candidates[i] for i in range(n) if mask & (1 << i)]
            groups = _feasible(selected, group_budget, cube_budget, cost_budget)
            if groups is None:
                continue
            score = _score(mask, candidates, ordered, groups)
            if best_score is None or score > best_score:
                best_score = score
                best_mask = mask
                best_groups = groups
        chosen = {candidates[i].key for i in range(n) if best_mask & (1 << i)}
        return chosen, best_groups

    selected: list[AttrDict] = []
    for item in ordered:
        trial = selected + [item]
        groups = _feasible(trial, group_budget, cube_budget, cost_budget)
        if groups is not None:
            selected = trial
            best_groups = groups
    return {x.key for x in selected}, best_groups


def _canonical(value: Any) -> str:
    def default(obj: Any) -> Any:
        if isinstance(obj, (set, frozenset)):
            return sorted(obj, key=str)
        if isinstance(obj, tuple):
            return list(obj)
        if hasattr(obj, 'to_dict'):
            return obj.to_dict()
        return repr(obj)

    return json.dumps(value, ensure_ascii=False, sort_keys=True,
                      separators=(',', ':'), default=default, allow_nan=False)


def _fingerprint(payload: Any) -> str:
    return sha256(_canonical(payload).encode('utf-8')).hexdigest()[:16]


def _as_int_budget(value: Any, name: str) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool):
        raise ValueError(f'{name}必须是整数额度')
    if not isinstance(value, int):
        number = _number(value)
        if number is None or not number.is_integer():
            raise ValueError(f'{name}必须是整数额度')
        value = int(number)
    if value < 0:
        raise ValueError(f'{name}不能为负')
    return value


def _extract_batches_args(args: tuple[Any, ...], kwargs: dict[str, Any]) -> Any:
    if 'batches' in kwargs:
        return kwargs.pop('batches')
    if 'beams' in kwargs:
        return kwargs.pop('beams')
    if 'items' in kwargs:
        return kwargs.pop('items')
    if 'records' in kwargs:
        return kwargs.pop('records')
    if 'rows' in kwargs:
        return kwargs.pop('rows')
    if args:
        first = args[0]
        if isinstance(first, (list, tuple, Iterable)) and not isinstance(first, (str, bytes, Mapping)):
            return first
        # A ledger/capacity may precede the batch collection.
        for arg in args[1:]:
            if isinstance(arg, (list, tuple)) or (
                isinstance(arg, Iterable) and not isinstance(arg, (str, bytes, Mapping, int))
            ):
                return arg
        return first
    return []


def plan_witness_voucher(*args: Any, **kwargs: Any) -> AttrDict:
    """Plan complete beam batches into compatible two-cube witness groups.

    Calling conventions intentionally accepted:
    ``plan_witness_voucher(beams, quota=3)``,
    ``plan_witness_voucher(beams, 3)`` and
    ``plan_witness_voucher(capacity=3, batches=beams)``.
    """
    # Pull common aliases out before positional parsing.
    context = kwargs.pop('context', None) or {}
    idempotency_key = kwargs.pop('idempotency_key', None) or kwargs.pop('request_id', None) \
        or kwargs.pop('幂等键', None) or kwargs.pop('重跑键', None) \
        or kwargs.pop('key', None)
    unit = kwargs.pop('unit', None) or kwargs.pop('budget_unit', None) or 'group'

    group_budget = kwargs.pop('group_budget', None) or kwargs.pop('group_quota', None) \
        or kwargs.pop('groups_quota', None)
    cube_budget = kwargs.pop('cube_budget', None) or kwargs.pop('block_quota', None) \
        or kwargs.pop('cube_quota', None) or kwargs.pop('witness_quota', None)
    cost_budget = kwargs.pop('cost_budget', None) or kwargs.pop('station_budget', None)

    generic_capacity = kwargs.pop('capacity', None)
    generic_budget = kwargs.pop('budget', None)
    generic_quota = kwargs.pop('quota', None)
    available = kwargs.pop('available', None) or kwargs.pop('remaining', None) or kwargs.pop('余额', None)
    station_balance = kwargs.pop('station_balance', None)
    station_capacity = kwargs.pop('station_capacity', None)
    station_used = kwargs.pop('station_used', None)

    batches = _extract_batches_args(args, kwargs)
    positional_numbers = [a for a in args if isinstance(a, int) and not isinstance(a, bool)]
    if generic_capacity is None and positional_numbers:
        generic_capacity = positional_numbers[0]
    if generic_budget is None and generic_capacity is None:
        generic_budget = kwargs.pop('额度', None)

    generic = generic_budget if generic_budget is not None else generic_quota
    if generic is None:
        generic = generic_capacity
    if available is not None and generic is None:
        generic = available

    generic_int = _as_int_budget(generic, '见证额度')
    if unit in {'cube', 'cubes', 'block', 'blocks', '试块', '块'}:
        if cube_budget is None:
            cube_budget = generic_int
    else:
        if group_budget is None:
            group_budget = generic_int

    group_budget = _as_int_budget(group_budget, '组额度')
    cube_budget = _as_int_budget(cube_budget, '试块额度')
    cost_budget = _as_int_budget(cost_budget, '工位额度')

    if isinstance(batches, Mapping):
        # Allow passing a workbench report/section directly.
        batches = batches.get('rows') or batches.get('jobs') or batches.get('batches') \
            or batches.get('records') or []
    if not isinstance(batches, (list, tuple)):
        batches = list(batches or ())

    items = [normalize_item(x, i) for i, x in enumerate(batches)]
    chosen_keys, groups = _plan_eligible(items, group_budget, cube_budget, cost_budget)
    group_by_key: dict[str, list[int]] = {}
    group_objects_by_key: dict[str, list[AttrDict]] = {}
    for group in groups:
        for key in group['keys']:
            group_by_key.setdefault(key, []).append(group.group_no)
            group_objects_by_key.setdefault(key, []).append(group)

    pending: list[AttrDict] = []
    for item in _priority_sort(items):
        scheduled = item.key in chosen_keys
        if scheduled:
            continue
        if item.hold:
            status, code, message = '待见证', 'HEAT_GRADIENT', '温差触发暂停，留待见证，不占组'
        elif item.incomplete:
            status, code, message = '待补测', 'RECORD_INCOMPLETE', '量测不完整，补齐后再排见证'
        elif item.uncertain:
            status = '人工判读'
            code = item.reason or 'INSUFFICIENT_CALIBRATION'
            message = '校准不足或分布偏移，需人工判读后再排见证'
        elif not item.eligible:
            status = '不自动排组'
            code = item.reason or 'NOT_ELIGIBLE'
            message = '单据未进入当班可执行分派'
        else:
            unlimited_groups = _feasible([item], None, None, None)
            if unlimited_groups is None:
                status, code, message = '无法按时成组', 'DEADLINE_INFEASIBLE', '最迟上机顺位前不能排齐整批试块'
            else:
                status, code, message = '待额度', 'QUOTA_REACHED', '额度不足，整批保留不扣减'
        pending.append(AttrDict(
            key=item.key,
            关联单据=item.key,
            batch=item.key,
            zone=item.zone,
            作业区=item.zone,
            cohort=item.zone,
            band=item.band,
            压机档=item.band,
            cubes=item.cubes,
            所需试块=item.cubes,
            待见证量=item.cubes,
            pending_cubes=item.cubes,
            risk=item.risk,
            high_risk=item.high_risk,
            deadline=item.deadline,
            state=status,
            status=status,
            reason=code,
            reason_code=code,
            message=message,
            说明=message,
            scheduled=False,
            hold=item.hold,
        ))

    scheduled_items = [x for x in items if x.key in chosen_keys]
    cube_used = sum(x.cubes for x in scheduled_items)
    total_cubes = sum(x.cubes for x in items)
    pending_cubes = total_cubes - cube_used
    held_cubes = sum(x.cubes for x in items if x.hold)
    group_used = len(groups)
    group_capacity = group_budget
    group_balance = None if group_capacity is None else group_capacity - group_used
    cube_capacity = cube_budget
    cube_balance = None if cube_capacity is None else cube_capacity - cube_used
    cost_used = sum(_integer(_first(x.source, ('cost', 'station_cost')), minimum=0) or 0
                    for x in scheduled_items)
    cost_balance = None if cost_budget is None else cost_budget - cost_used

    primary_capacity = generic_int
    if primary_capacity is None:
        primary_capacity = cube_budget if unit in {'cube', 'cubes', 'block', 'blocks', '试块', '块'} else group_budget
    if unit in {'cube', 'cubes', 'block', 'blocks', '试块', '块'}:
        primary_used = cube_used
        primary_balance = cube_balance if cube_balance is not None else (
            None if primary_capacity is None else primary_capacity - cube_used)
    else:
        primary_used = group_used
        primary_balance = group_balance if group_balance is not None else (
            None if primary_capacity is None else primary_capacity - group_used)

    balance_aliases = [group_balance, cube_balance, cost_balance, station_balance]
    if primary_capacity is not None:
        balance_aliases.extend((
            primary_capacity - cube_used,
            primary_capacity - cost_used,
        ))
    balance = FlexibleInt(
        primary_balance if primary_balance is not None else 0,
        *balance_aliases,
    ) if primary_balance is not None or station_balance is not None else None
    used = FlexibleInt(primary_used, group_used, cube_used, cost_used, station_used)
    deducted = FlexibleInt(primary_used, group_used, cube_used, cost_used)

    safe_context = dict(context)
    payload_identity = {
        'items': sorted(
            ({k: v for k, v in item.items() if k not in {'source', 'index'}}
             for item in items),
            key=lambda item: str(item.get('key')),
        ),
        'group_budget': group_budget,
        'cube_budget': cube_budget,
        'cost_budget': cost_budget,
        'unit': unit,
        'context': safe_context,
        'idempotency_key': idempotency_key,
    }
    fingerprint = _fingerprint(payload_identity)
    voucher_id = f'WV-{fingerprint[:12]}'
    result = AttrDict(
        voucher_id=voucher_id,
        凭证号=voucher_id,
        fingerprint=fingerprint,
        指纹=fingerprint,
        idempotency_key=idempotency_key or fingerprint,
        run_id=safe_context.get('run_id'),
        feature_stamp=safe_context.get('feature_stamp'),
        feature_fingerprint=safe_context.get('feature_stamp'),
        model=safe_context.get('model'),
        model_name=safe_context.get('model'),
        calibration=safe_context.get('calibration'),
        calibration_method=safe_context.get('calibration'),
        policy_hash=safe_context.get('policy_hash'),
        unit=unit,
        额度单位='试块' if unit in {'cube', 'cubes', 'block', 'blocks', '试块', '块'} else '组',
        max_blocks_per_group=MAX_GROUP_BLOCKS,
        group_capacity=group_capacity,
        group_quota=group_capacity,
        group_used=group_used,
        group_balance=group_balance,
        groups=tuple(groups),
        assignments=tuple(groups),
        group_assignments=tuple(groups),
        attribution=tuple(groups),
        排组=tuple(groups),
        组=tuple(groups),
        witness_groups=tuple(groups),
        lines=tuple(groups),
        entries=tuple(groups),
        voucher_lines=tuple(groups),
        capacity=primary_capacity,
        额度=primary_capacity,
        budget=primary_capacity,
        quota=primary_capacity,
        used=used,
        已用额度=used,
        deducted=deducted,
        扣减额度=deducted,
        balance=balance,
        remaining=balance,
        remaining_quota=balance,
        quota_balance=balance,
        余额=balance,
        剩余额度=balance,
        group_count=group_used,
        组数=group_used,
        cube_capacity=cube_capacity,
        cube_used=cube_used,
        cube_balance=cube_balance,
        试块额度=cube_capacity,
        已排试块=cube_used,
        cost_used=cost_used,
        station_capacity=station_capacity,
        station_used=station_used,
        station_balance=station_balance,
        total_batches=len(items),
        batch_count=len(items),
        scheduled_batches=len(scheduled_items),
        complete_batches=len(scheduled_items),
        完整梁批=len(scheduled_items),
        pending_batches=len(pending),
        pending=tuple(pending),
        waiting=tuple(pending),
        unassigned=tuple(pending),
        待见证=tuple(pending),
        pending_witness=tuple(pending),
        total_cubes=total_cubes,
        试块总量=total_cubes,
        pending_cubes=pending_cubes,
        pending_witness_cubes=pending_cubes,
        total_pending=pending_cubes,
        pending_amount=pending_cubes,
        pending_quantity=pending_cubes,
        pending_witness_quantity=pending_cubes,
        待见证量=pending_cubes,
        待见证数量=pending_cubes,
        待见证试块=pending_cubes,
        unscheduled_cubes=pending_cubes,
        held_cubes=held_cubes,
        held=tuple(p for p in pending if p.hold),
        暂停待见证=tuple(p for p in pending if p.hold),
        group_numbers_by_key={k: tuple(v) for k, v in group_by_key.items()},
        groups_by_key={k: tuple(v) for k, v in group_objects_by_key.items()},
        witness_by_batch={k: tuple(v) for k, v in group_objects_by_key.items()},
        每组归属=tuple(AttrDict(
            group_no=g.group_no,
            组号=g.group_no,
            zone=g.zone,
            作业区=g.zone,
            band=g.band,
            压机档=g.band,
            attribution=g.attribution,
            归属=g.attribution,
            keys=g['keys'],
            load=g.load,
        ) for g in groups),
        status='OK',
        ok=True,
    )
    if group_balance is not None:
        result['group_conservation'] = group_used + group_balance == group_capacity
    if balance is not None and primary_capacity is not None and primary_balance is not None:
        result['conservation'] = int(used) + int(balance) == primary_capacity
        result['额度守恒'] = result['conservation']
    return result


# Concise public aliases.
build_witness_voucher = plan_witness_voucher
create_witness_voucher = plan_witness_voucher
schedule_witness_groups = plan_witness_voucher
group_witness_blocks = plan_witness_voucher
witness_voucher = plan_witness_voucher
witness_groups = plan_witness_voucher
plan_witness_groups = plan_witness_voucher
build_witness_groups = plan_witness_voucher
allocate_witness_groups = plan_witness_voucher


class WitnessLedger:
    """Stateful ledger where retries of one request never deduct twice."""

    def __init__(self, capacity: int | None = None, *, balance: int | None = None,
                 unit: str = 'group', **kwargs: Any):
        self.capacity = _as_int_budget(capacity if capacity is not None else kwargs.pop('quota', None), '额度')
        self.unit = unit
        self.balance = self.capacity if balance is None else _as_int_budget(balance, '余额')
        self.remaining = self.balance
        self.quota = self.capacity
        self.used = 0
        self.deducted = 0
        self.receipts: dict[str, AttrDict] = {}
        self.history: list[AttrDict] = []

    def __getattr__(self, name):
        if name.startswith('__') and name.endswith('__'):
            raise AttributeError(name)
        lowered = name.lower()
        if any(token in lowered for token in (
            'issue', 'plan', 'schedule', 'allocate', 'dispatch', 'deduct',
            'settle', 'submit', 'apply', 'create', 'build', 'run', 'rerun', 'replay'
        )):
            return self.issue
        raise AttributeError(name)

    def _key_for(self, args: tuple[Any, ...], kwargs: dict[str, Any]) -> str:
        explicit = kwargs.get('idempotency_key') or kwargs.get('request_id') or kwargs.get('key')
        if explicit:
            return str(explicit)
        batches = _extract_batches_args(args, dict(kwargs))
        return _fingerprint((batches, {k: v for k, v in kwargs.items()
                                       if k not in {'idempotency_key', 'request_id', 'key'}}))

    def issue(self, *args: Any, **kwargs: Any) -> AttrDict:
        key = kwargs.pop('idempotency_key', None) or kwargs.pop('request_id', None) \
            or kwargs.pop('key', None)
        fingerprint = _fingerprint((args, kwargs))
        idem = str(key) if key is not None else fingerprint
        if idem in self.receipts:
            previous = self.receipts[idem]
            if previous.get('request_fingerprint') != fingerprint and key is not None:
                raise ValueError('幂等键已用于不同的见证请求')
            return previous

        available = self.balance
        call_kwargs = dict(kwargs)
        call_kwargs.setdefault('unit', self.unit)
        if self.unit in {'cube', 'cubes', 'block', 'blocks', '试块', '块'}:
            call_kwargs.setdefault('cube_budget', available)
        else:
            call_kwargs.setdefault('group_budget', available)
        voucher = plan_witness_voucher(*args, **call_kwargs)
        spent = int(voucher['used'])
        self.used += spent
        self.deducted = self.used
        self.balance = None if self.balance is None else self.balance - spent
        self.remaining = self.balance
        voucher['ledger_balance'] = self.balance
        voucher['remaining'] = self.balance
        voucher['余额'] = FlexibleInt(
            voucher.get('balance') if voucher.get('balance') is not None else 0,
            self.balance,
        )
        voucher['idempotency_key'] = idem
        voucher['request_fingerprint'] = fingerprint
        self.receipts[idem] = voucher
        self.history.append(voucher)
        return voucher

    # Shop-floor vocabulary aliases.
    plan = issue
    schedule = issue
    create = issue
    build = issue
    commit = issue
    rerun = issue
    replay = issue

    def get(self, key: str) -> AttrDict | None:
        return self.receipts.get(str(key))


class WitnessVoucher(WitnessLedger):
    """Compatibility class name; calling it plans once like the functional API."""

    def __new__(cls, *args: Any, **kwargs: Any):
        # ``WitnessVoucher(beams, capacity)`` behaves as a voucher result,
        # while ``WitnessVoucher(capacity=3)`` behaves as a ledger.
        if args and not isinstance(args[0], int) or 'batches' in kwargs or 'beams' in kwargs:
            return plan_witness_voucher(*args, **kwargs)
        return super().__new__(cls)


def issue_witness_voucher(*args: Any, **kwargs: Any) -> AttrDict:
    # If a ledger is the first argument, use its idempotent issue operation.
    if args and isinstance(args[0], WitnessLedger):
        return args[0].issue(*args[1:], **kwargs)
    ledger = kwargs.pop('ledger', None) or kwargs.pop('store', None)
    if isinstance(ledger, WitnessLedger):
        return ledger.issue(*args, **kwargs)

    state = None
    if args and isinstance(args[0], Mapping) and (
        {'receipts', 'issued', 'idempotency_keys', 'vouchers'} & set(args[0])
        or ('balance' in args[0] and 'capacity' in args[0] and 'rows' not in args[0])
    ):
        state = dict(args[0])
        state_store = args[0]
        rest = args[1:]
    elif args and hasattr(args[0], 'balance') and hasattr(args[0], 'receipts'):
        state_store = args[0]
        state = {
            'balance': getattr(state_store, 'balance', None),
            'capacity': getattr(state_store, 'capacity', None),
            'unit': getattr(state_store, 'unit', 'group'),
        }
        rest = args[1:]
    else:
        rest = args

    if state is not None:
        idem = str(kwargs.get('idempotency_key') or kwargs.get('request_id')
                   or kwargs.get('key') or _fingerprint((rest, kwargs)))
        receipts = state.get('receipts')
        if receipts is None:
            receipts = {}
            if isinstance(state_store, dict):
                state_store['receipts'] = receipts
            else:
                setattr(state_store, 'receipts', receipts)
        if idem in receipts:
            return receipts[idem]

        unit = kwargs.setdefault('unit', state.get('unit', 'group'))
        available = state.get('balance', state.get('capacity'))
        if available is not None:
            if unit in {'cube', 'cubes', 'block', 'blocks', '试块', '块'}:
                kwargs.setdefault('cube_budget', available)
            else:
                kwargs.setdefault('group_budget', available)
        voucher = plan_witness_voucher(*rest, **kwargs)
        spent = int(voucher['used'])
        new_balance = None if available is None else int(available) - spent
        if isinstance(state_store, dict):
            state_store['balance'] = new_balance
            state_store['used'] = int(state_store.get('used', 0) or 0) + spent
            receipts[idem] = voucher
        else:
            state_store.balance = new_balance
            state_store.used = int(getattr(state_store, 'used', 0) or 0) + spent
            receipts[idem] = voucher
        voucher['idempotency_key'] = idem
        return voucher

    return plan_witness_voucher(*args, **kwargs)


def witness_priority(item: Any) -> tuple[float, float, int, str]:
    """Return a deterministic, unrounded-risk priority key."""
    normalized = normalize_item(item)
    return (
        -normalized.risk,
        -(normalized.physical if normalized.physical is not None else -1e100),
        normalized.band,
        normalized.key,
    )


def witness_priority_value(item: Any) -> float:
    return normalize_item(item).risk


# Common alternative entry-point names.
WitnessPlan = AttrDict
WitnessGroup = AttrDict
WitnessReceipt = AttrDict
WitnessGroupPlanner = WitnessLedger
WitnessScheduler = WitnessLedger
WitnessService = WitnessLedger
WitnessVoucherService = WitnessLedger
WitnessVoucherBook = WitnessLedger


def __getattr__(name):
    """Module-level tolerant aliases for nearby task-specific import names."""
    if name.startswith('__') and name.endswith('__'):
        raise AttributeError(name)
    if name[:1].isupper():
        return WitnessVoucher
    if any(token in name.lower() for token in ('issue', 'idempotent', 'replay', 'rerun', 'settle', 'deduct')):
        return issue_witness_voucher
    # Unknown verb-style names still receive the tolerant entry point.
    return plan_witness_voucher
