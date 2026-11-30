"""Private child entry point. Use offline_workload, not this module directly."""
import json
import os
from pathlib import Path
import sys
import threading
import time

# -I excludes cwd and PYTHONPATH. Add only the known checkout.
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from tools.benchmarks.common import GIB, clock_flags, digest
from tools.benchmarks.isolation import install


def fixture_payload(count, bars):
    """Integer-cent generator v1: no RNG, current dates, provider or local files."""
    universe = [f'SYN{i:04d}' for i in range(count)]
    frames = {}
    for stock, symbol in enumerate([*universe, 'SYNMARKET']):
        rows = []
        for day in range(bars):
            triangle = 40 - abs((day * 3 + stock * 7) % 80 - 40)
            close = 10000 + stock * 137 + day * 3 + triangle * 19
            opening = close + ((day + stock) % 9 - 4) * 7
            rows.append([opening, max(opening, close) + 65,
                         min(opening, close) - 61, close, 100000 + (day * 7919 + stock * 997) % 90000])
        frames[symbol] = rows
    return universe, frames


def canonical(value):
    """Eight decimal places tolerate insignificant numerical-library variation."""
    if isinstance(value, dict):
        return {k: canonical(v) for k, v in value.items() if k not in ('rank', 'trade_rank')}
    if isinstance(value, (list, tuple)):
        return [canonical(v) for v in value]
    if hasattr(value, 'isoformat'):
        return value.isoformat()
    if hasattr(value, 'item'):
        return canonical(value.item())
    if isinstance(value, float):
        return round(value, 8)
    return value


class MemorySampler:
    def __init__(self, process, interval):
        self.process, self.interval = process, interval
        self.stop_event = threading.Event()
        self.peak = None
        self.samples = 0
        self.reasons = []
        self.thread = threading.Thread(target=self.run, daemon=True)

    def sample(self):
        try:
            rss = self.process.memory_info().rss / GIB
            self.peak = max(self.peak or 0, rss)
            self.samples += 1
        except Exception:
            self.reasons.append('memory_unavailable')

    def run(self):
        wall, mono = time.time(), time.monotonic()
        while not self.stop_event.wait(self.interval):
            next_wall, next_mono = time.time(), time.monotonic()
            self.reasons.extend(clock_flags(next_wall-wall, next_mono-mono, self.interval))
            self.sample()
            wall, mono = next_wall, next_mono

    def __enter__(self):
        self.sample()
        self.thread.start()
        return self

    def __exit__(self, *exc):
        self.stop_event.set()
        self.thread.join()
        self.sample()


def execute(config):
    import pandas as pd
    import psutil
    from autot.application.scanner_service import run_scan
    from autot.performance.performance_tracker import PerformanceTracker
    from autot.settings.models import SettingsState
    from autot.settings.context import analysis_settings
    from autot.indicators.technical_indicators import add_all_indicators
    from autot.backtest.backtester import run_backtest
    from autot.ranking.ranking_engine import calculate_stock_score

    universe, payload = fixture_payload(config['symbols'], config['bars'])
    state = SettingsState()  # explicit in-memory baseline, never SettingsStore.load()
    dates = pd.date_range('2020-01-01', periods=config['bars'], freq='B')
    frames = {}
    for symbol, rows in payload.items():
        frame = pd.DataFrame(rows, columns=['Open', 'High', 'Low', 'Close', 'Volume'], index=dates)
        for column in ('Open', 'High', 'Low', 'Close'):
            frame[column] = frame[column] / 100
        frames[symbol] = frame

    def analyse(symbol, frame, benchmark, tracker):
        tracker.start(symbol + '_indicators')
        calculated = add_all_indicators(frame, analysis_settings().strategies)
        tracker.stop(symbol + '_indicators')
        tracker.start(symbol + '_backtest')
        backtest = run_backtest(calculated)
        tracker.stop(symbol + '_backtest')
        score = calculate_stock_score(**{k: backtest[k] for k in
                    ('return_percent', 'max_drawdown', 'win_rate', 'total_trades')})
        return dict(symbol=symbol, score=score, signal='HOLD', trade_quality_score=0,
                    opportunity_score=0, backtest=backtest,
                    indicator_tail=calculated.iloc[-1].to_dict()), None

    runs = []
    for index in range(config['warmup'] + config['repeats']):
        tracker = PerformanceTracker()
        diagnostics = {}
        error = None
        result = None
        with MemorySampler(psutil.Process(), config['sample_interval']) as memory:
            wall, mono, cpu = time.time(), time.perf_counter(), time.process_time()
            try:
                result = run_scan(universe='synthetic-v1', period='fixed', interval='1d',
                    top_n=len(universe), tracker=tracker, analyse_func=analyse,
                    universe_loader=lambda _: list(universe),
                    batch_data_loader=lambda **kw: {s: frames[s].copy(deep=True) for s in kw['symbols']},
                    benchmark_data_loader=lambda *args: frames['SYNMARKET'].copy(deep=True),
                    benchmark_symbol='SYNMARKET', max_workers=config['workers'],
                    diagnostics=diagnostics, settings_state=state)
            except Exception as exc:
                error = type(exc).__name__  # never persist paths, credentials or exception text
            elapsed, wall_elapsed, cpu_elapsed = time.perf_counter()-mono, time.time()-wall, time.process_time()-cpu
        reasons = list(memory.reasons)
        if abs(wall_elapsed-elapsed) > max(.5, config['sample_interval'] * .2):
            reasons.append('clock_discontinuity_or_suspend')
        successful = len(result['results']) if result else 0
        if successful != len(universe) or diagnostics.get('failures') or error:
            reasons.append('failed_or_incomplete_scan')
        checksum = None
        if result and not reasons:
            # Scanner tie ranks depend on thread completion order. Compare content
            # in symbol order, with ranks excluded; scores remain part of the hash.
            checksum = digest(canonical(sorted(result['results'], key=lambda r: r['symbol'])))
        runs.append(dict(iteration=index, warmup=index < config['warmup'], valid=not reasons,
                         invalid_reasons=sorted(set(reasons)), error_type=error,
                         duration_s=elapsed, duration_wall_s=wall_elapsed, cpu_seconds=cpu_elapsed,
                         analysis_s=tracker.timings.get('Analyse Stocks', {}).get('elapsed'),
                         processing_wall_s=elapsed-tracker.timings.get('Batch Download', {}).get('elapsed', 0),
                         fixture_loading_s=tracker.timings.get('Batch Download', {}).get('elapsed'),
                         processing_worker_s=sum(t['elapsed'] for k, t in tracker.timings.items()
                                                 if k.endswith(('_indicators', '_backtest'))),
                         successful_symbols=successful, failed_symbols=len(universe)-successful,
                         symbols_per_second=successful/elapsed if not reasons else None,
                         peak_sampled_rss_gib=memory.peak, memory_samples=memory.samples,
                         output_checksum=checksum))
    return dict(runs=runs, fixture_checksum=digest(dict(generator='integer-ohlcv-v1',
                start='2020-01-01', frequency='B', prices='integer cents', frames=payload)),
                universe_checksum=digest(universe), ordered_universe=universe,
                settings_checksum=digest(state.model_dump(mode='json')),
                equivalence_policy='symbol-sorted content, no completion-order tie ranks; floats rounded to 8 decimals')


def main():
    # This file is only launched by the controller with a fresh temporary cwd.
    config = json.loads(sys.stdin.read())
    temp = Path.cwd()
    if os.environ.get('AUTOT_DATA_DIR') != str(temp / 'data') or temp == ROOT:
        raise SystemExit('Offline isolation precondition failed')
    install(temp, ROOT)
    try:
        result = execute(config)
    except Exception as exc:
        print(json.dumps({'worker_error': type(exc).__name__}))
        return 2
    print(json.dumps(result, allow_nan=False))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
