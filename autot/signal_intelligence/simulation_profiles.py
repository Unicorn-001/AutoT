"""Versioned experiments. Never imported by production settings."""
from dataclasses import asdict, dataclass
from decimal import Context, Decimal, localcontext
import hashlib
import json

from autot.signal_intelligence.execution_simulator import nonnegative


def canonical_hash(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"),
                                     default=str, allow_nan=False).encode()).hexdigest()


@dataclass(frozen=True)
class SimulationConfig:
    name: str
    side: str
    mode: str = "ORIGINAL"
    version: int = 1
    delay_sessions: int = 0
    holding_sessions: int = 10
    level_anchor: str = "ORIGINAL"
    stop_distance: Decimal = Decimal("0")
    target_distance: Decimal = Decimal("0")
    atr_method: str = "SMA_TR_14"
    cost_bps: Decimal = Decimal("10")
    slippage_bps: Decimal = Decimal("5")
    minimum_risk_reward: Decimal = Decimal("0")
    maximum_stop_percent: Decimal | None = None
    extreme_stop_percent: Decimal = Decimal("10")
    selected: bool | None = None

    def __post_init__(self):
        if not self.name or self.side not in ("BUY", "SELL"):
            raise ValueError("Name and BUY/SELL side required")
        if type(self.version) is not int or self.version != 1:
            raise ValueError("Unsupported configuration version")
        if type(self.delay_sessions) is not int or self.delay_sessions not in (0, 1, 2):
            raise ValueError("Delay must be zero, one or two sessions")
        if type(self.holding_sessions) is not int or not 1 <= self.holding_sessions <= 252:
            raise ValueError("Holding sessions must be 1..252")
        if self.selected is not None and type(self.selected) is not bool:
            raise ValueError("Selected filter must be boolean or null")
        if self.mode not in ("ORIGINAL", "FIXED_PERCENT", "ATR"):
            raise ValueError("Unknown level mode")
        if self.level_anchor not in (("ORIGINAL",) if self.mode == "ORIGINAL" else
                                     ("MARKET_OPEN", "FILL")):
            raise ValueError("Invalid level anchor")
        if self.atr_method != "SMA_TR_14":
            raise ValueError("Only arithmetic mean of 14 true ranges is supported")
        for key in ("stop_distance", "target_distance", "cost_bps", "slippage_bps",
                    "minimum_risk_reward", "maximum_stop_percent", "extreme_stop_percent"):
            value = getattr(self, key)
            if value is None and key == "maximum_stop_percent":
                continue
            parsed = nonnegative(value)
            with localcontext(Context(prec=max(28, len(parsed.as_tuple().digits)))):
                object.__setattr__(self, key, parsed.normalize())
        if self.cost_bps >= 10000 or self.slippage_bps >= 10000:
            raise ValueError("Costs and slippage must be below 10000 bps")
        if self.mode != "ORIGINAL" and min(self.stop_distance, self.target_distance) <= 0:
            raise ValueError("Positive level distances required")
        if self.extreme_stop_percent <= 0:
            raise ValueError("Positive diagnostic threshold required")

    def definition(self):
        return asdict(self)

    @property
    def config_hash(self):
        return canonical_hash(self.definition())


def profiles_v1():
    specs = [
        ("buy_original_v1", "BUY", "ORIGINAL", 0, "0", "0"),
        ("buy_delay2_fixed_3_6_v1", "BUY", "FIXED_PERCENT", 2, "3", "6"),
        ("buy_delay2_atr_1.5_3_v1", "BUY", "ATR", 2, "1.5", "3"),
        ("buy_delay2_atr_2_4_v1", "BUY", "ATR", 2, "2", "4"),
        ("sell_original_v1", "SELL", "ORIGINAL", 0, "0", "0"),
        ("sell_delay0_fixed_3_6_v1", "SELL", "FIXED_PERCENT", 0, "3", "6"),
        ("sell_delay1_fixed_3_6_v1", "SELL", "FIXED_PERCENT", 1, "3", "6"),
    ]
    return tuple(SimulationConfig(name=name, side=side, mode=mode, delay_sessions=delay,
                                  stop_distance=stop, target_distance=target,
                                  level_anchor="ORIGINAL" if mode == "ORIGINAL" else "MARKET_OPEN")
                 for name, side, mode, delay, stop, target in specs)
