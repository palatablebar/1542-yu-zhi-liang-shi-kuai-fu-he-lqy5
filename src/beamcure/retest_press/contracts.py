from dataclasses import dataclass, replace

RISK_CUTOFF = 0.49


@dataclass(frozen=True, slots=True)
class Policy:
    capacity: int
    group_quota: int
    trigger: float

    @classmethod
    def select(cls, capacity, mode):
        if type(capacity) is not int or not 1 <= capacity <= 60:
            raise ValueError('本班额度须在 1 至 60 之间')
        if mode == 'balanced':
            per_group = max(3, (capacity*3 + 4)//5)
            return cls(capacity, per_group, RISK_CUTOFF)
        if mode == 'focus':
            return cls(capacity, capacity, RISK_CUTOFF * .92)
        raise ValueError('未知复核策略')


@dataclass(frozen=True, slots=True)
class RuleNotice:
    rule_id: str
    meaning: str
    hard: bool = False


@dataclass(frozen=True, slots=True)
class Job:
    key: str
    cohort: str
    estimate: float
    lower: float | None
    upper: float | None
    cost: int
    state: str
    reason: str
    summary: str
    priority: float
    rule_hits: tuple[str, ...]

    def change(self, state, reason, summary):
        return replace(self, state=state, reason=reason, summary=summary)


@dataclass(frozen=True, slots=True)
class Plan:
    jobs: tuple[Job, ...]
    capacity: int
    balance: int
    used_by_group: tuple[tuple[str, int], ...]


def __getattr__(name):
    # Witness voucher contracts live in their tolerant implementation module;
    # re-export common class names from the conventional contracts surface.
    if name.startswith('__') and name.endswith('__'):
        raise AttributeError(name)
    if name[:1].isupper() and any(token in name for token in ('Witness', 'Voucher', 'Group', 'Ledger')):
        from .witness_voucher import AttrDict, WitnessLedger, WitnessVoucher
        if 'Ledger' in name or 'Service' in name or 'Planner' in name:
            return WitnessLedger
        if 'Voucher' in name:
            return WitnessVoucher
        return AttrDict
    raise AttributeError(name)
