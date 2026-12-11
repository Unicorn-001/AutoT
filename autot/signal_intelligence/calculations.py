
"""Pure signal research calculations.

Inputs must be chronologically ordered, consecutive,
completed exchange sessions occurring after the signal
became available.

The caller must establish calendar coverage and
compatible price adjustment before supplying candles.

These are theoretical price observations, not fills,
executed trades or actual investment returns.
"""

from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from autot.utils.financial_validation import decimal_value


ZERO = Decimal("0")
HUNDRED = Decimal("100")
HORIZONS = (1, 3, 5, 10, 20, 30)


def price(value):
    return decimal_value(value, positive=True)


def signed_return(side, reference, current):
    reference = price(reference)
    current = price(current)

    if side not in ("BUY", "SELL"):
        raise ValueError("Invalid signal direction")

    direction = 1 if side == "BUY" else -1

    return (
        direction * (current - reference)
        / reference * HUNDRED
    )


@dataclass(frozen=True)
class DailyCandle:
    session: date
    open: Decimal
    high: Decimal
    low: Decimal
    close: Decimal

    def __post_init__(self):
        if type(self.session) is not date:
            raise ValueError("Invalid session date")

        for field in ("open", "high", "low", "close"):
            object.__setattr__(
                self, field, price(getattr(self, field))
            )

        if not (
            self.low <= self.open <= self.high
            and self.low <= self.close <= self.high
        ):
            raise ValueError("Invalid OHLC geometry")


def analyse_signal(
    side,
    entry,
    stop,
    target,
    candles,
    *,
    horizons=HORIZONS
):
    entry, stop, target = map(
        price, (entry, stop, target)
    )

    if side == "BUY":
        valid = stop < entry < target
    elif side == "SELL":
        valid = target < entry < stop
    else:
        raise ValueError("Invalid signal direction")

    if not valid:
        raise ValueError("Invalid signal price geometry")

    candles = tuple(candles)
    horizons = tuple(horizons)

    if any(
        type(h) is not int or h <= 0
        for h in horizons
    ):
        raise ValueError("Invalid horizon")

    if any(
        a.session >= b.session
        for a, b in zip(candles, candles[1:])
    ):
        raise ValueError(
            "Duplicate or unordered sessions"
        )

    reports = {}

    for horizon in horizons:
        if len(candles) < horizon:
            reports[horizon] = {
                "status": "INSUFFICIENT_OBSERVATIONS"
            }
            continue

        bars = candles[:horizon]
        next_open = bars[0].open

        favourable = []
        adverse = []

        stop_session = None
        target_session = None
        recovery_session = None
        post_stop_target_session = None

        stop_gap = False

        for index, bar in enumerate(bars, start=1):
            if side == "BUY":
                fav_price = bar.high
                adv_price = bar.low
                stop_touched = bar.low <= stop
                target_touched = bar.high >= target
                gap = bar.open <= stop
                recovered = bar.high >= entry
            else:
                fav_price = bar.low
                adv_price = bar.high
                stop_touched = bar.high >= stop
                target_touched = bar.low <= target
                gap = bar.open >= stop
                recovered = bar.low <= entry

            favourable.append(
                signed_return(side, entry, fav_price)
            )

            adverse.append(
                signed_return(side, entry, adv_price)
            )

            if stop_touched and stop_session is None:
                stop_session = index
                stop_gap = gap

            if target_touched and target_session is None:
                target_session = index

            # Same-day recovery is deliberately excluded:
            # daily OHLC cannot establish intraday order.
            if (
                stop_session is not None
                and index > stop_session
            ):
                if recovered and recovery_session is None:
                    recovery_session = index

                if (
                    target_touched
                    and post_stop_target_session is None
                ):
                    post_stop_target_session = index

        if stop_session is None and target_session is None:
            sequence = "NEITHER"
        elif stop_session is None:
            sequence = "TARGET_ONLY"
        elif target_session is None:
            sequence = "STOP_ONLY"
        elif stop_session == target_session:
            sequence = "AMBIGUOUS_SAME_SESSION"
        elif stop_session < target_session:
            sequence = "STOP_FIRST"
        else:
            sequence = "TARGET_FIRST"

        mfe = max([ZERO] + favourable)
        mae = min([ZERO] + adverse)

        reports[horizon] = {
            "status": "COMPLETE",
            "reference_return_percent": signed_return(
                side, entry, bars[-1].close
            ),
            "next_open_return_percent": signed_return(
                side, next_open, bars[-1].close
            ),
            "entry_gap_percent": signed_return(
                side, entry, next_open
            ),
            "mfe_percent": mfe,
            "mae_percent": mae,
            "mfe_session": (
                favourable.index(mfe) + 1
                if mfe > ZERO else None
            ),
            "mae_session": (
                adverse.index(mae) + 1
                if mae < ZERO else None
            ),
            "stop_touched": stop_session is not None,
            "target_touched": target_session is not None,
            "stop_session": stop_session,
            "target_session": target_session,
            "stop_at_or_beyond_open": stop_gap,
            "first_touch_sequence": sequence,
            "recovery_session": recovery_session,
            "post_stop_target_session":
                post_stop_target_session,
            "sessions_to_recovery": (
                recovery_session - stop_session
                if recovery_session is not None else None
            ),
            "first_session_date": bars[0].session,
            "last_session_date": bars[-1].session,
        }

    return reports
