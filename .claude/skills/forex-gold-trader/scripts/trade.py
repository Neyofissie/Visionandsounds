#!/usr/bin/env python3
"""Forex and gold: position sizing, expectancy, backtests, trade journal.

Standard library only. Makes no network calls and places no orders.
"""
import argparse
import csv
import datetime as dt
import math
import os
import random
import statistics as st
import sys


def die(msg):
    sys.exit(f"error: {msg}")


def positive(text):
    value = float(text)
    if not math.isfinite(value) or value <= 0:
        raise argparse.ArgumentTypeError("must be a number above 0")
    return value


def non_negative(text):
    value = float(text)
    if not math.isfinite(value) or value < 0:
        raise argparse.ArgumentTypeError("must be 0 or more")
    return value


def percent(text):
    value = positive(text)
    if value >= 100:
        raise argparse.ArgumentTypeError("must be between 0 and 100")
    return value


def whole(text):
    value = int(text)
    if value < 1:
        raise argparse.ArgumentTypeError("must be a whole number of 1 or more")
    return value


def clean_pair(text):
    pair = text.upper().replace("/", "").replace("_", "").replace("-", "")
    pair = {"GOLD": "XAUUSD"}.get(pair, pair)
    if len(pair) != 6 or not pair.isalpha():
        raise argparse.ArgumentTypeError("use a pair such as EURUSD or XAUUSD")
    return pair


# --- size -----------------------------------------------------------------

def cmd_size(a):
    base, quote, cur = a.pair[:3], a.pair[3:], a.currency.upper()
    if a.entry == a.stop:
        die("entry and stop are the same price")
    long = a.stop < a.entry
    if a.target is not None and (a.target > a.entry) != long:
        die("target must be on the opposite side of entry from the stop")

    if quote == cur:
        rate = 1.0
    elif base == cur:
        rate = 1 / a.entry
    elif a.rate:
        rate = a.rate
    else:
        die(f"pass --rate: the value of 1 {quote} in {cur}")

    contract = a.contract or (100 if base == "XAU" else 100_000)
    budget = a.account * a.risk / 100
    loss_per_lot = (abs(a.entry - a.stop) + a.spread) * contract * rate
    raw = budget / loss_per_lot
    lots = math.floor(raw / a.step + 1e-9) * a.step

    print(f"{a.pair} {'long' if long else 'short'}  entry {a.entry:g}  stop {a.stop:g}")
    print(f"Risk budget:      {budget:,.2f} {cur} ({a.risk:g}%)")
    if lots <= 0:
        need = a.step * loss_per_lot
        print(f"NO TRADE: the smallest size ({a.step:g} lots) would risk "
              f"{need:,.2f} {cur} ({need / a.account:.2%}).")
        return
    print(f"Position size:    {lots:.4g} lots ({lots * contract:,.6g} units, "
          f"contract {contract:g})")
    print(f"Loss at stop:     {lots * loss_per_lot:,.2f} {cur} including spread")
    if a.target is not None:
        gain = (abs(a.target - a.entry) - a.spread) * contract * rate
        ratio = gain / loss_per_lot
        print(f"Gain at target:   {lots * gain:,.2f} {cur} after spread")
        print(f"Reward to risk:   {ratio:.2f}")
        if ratio > 0:
            print(f"Break-even wins:  {1 / (1 + ratio):.1%}")
        else:
            print("NO TRADE: the spread is larger than the target distance.")
    exposure = lots * contract * a.entry * rate
    print(f"Exposure:         {exposure:,.2f} {cur} ({exposure / a.account:.1f}x account)")
    if a.leverage:
        margin = exposure / a.leverage
        print(f"Margin needed:    {margin:,.2f} {cur} at 1:{a.leverage:g}")
        if margin > a.account:
            print("WARNING: margin is larger than the account.")
    if a.risk > 1:
        print("WARNING: risk is above 1% of the account.")
    print("A price gap or slippage can make the loss larger than shown.")


# --- odds -----------------------------------------------------------------

def cmd_odds(a):
    p, win, loss = a.win_rate / 100, a.reward - a.cost, 1 + a.cost
    if win <= 0:
        die("cost is larger than the reward")
    edge = p * win - (1 - p) * loss
    print(f"Expectancy:       {edge:+.3f}R per trade (1R = amount risked)")
    print(f"Break-even wins:  {loss / (win + loss):.1%} (you entered {p:.1%})")

    rng = random.Random(a.seed)
    ends, drops, streaks = [], [], []
    for _ in range(a.sims):
        bal = peak = 1.0
        drop = run = worst = 0
        for _ in range(a.trades):
            if rng.random() < p:
                bal *= 1 + a.risk / 100 * win
                run = 0
            else:
                bal *= max(0, 1 - a.risk / 100 * loss)
                run += 1
                worst = max(worst, run)
            peak = max(peak, bal)
            drop = max(drop, 1 - bal / peak)
        ends.append(bal - 1)
        drops.append(drop)
        streaks.append(worst)
    ends.sort()
    drops.sort()
    at = lambda xs, q: xs[min(len(xs) - 1, int(q * len(xs)))]
    print(f"\n{a.sims:,} simulations of {a.trades} trades at {a.risk:g}% risk:")
    print(f"Account change:   {at(ends, .05):+.1%} (bad 5%)  {at(ends, .5):+.1%} (middle)  "
          f"{at(ends, .95):+.1%} (good 5%)")
    print(f"Ended at a loss:  {sum(e < 0 for e in ends) / a.sims:.1%} of runs")
    print(f"Worst drawdown:   {at(drops, .5):.1%} (middle)  {at(drops, .95):.1%} (bad 5%)")
    print(f"Losing streak:    {st.median(streaks):g} in a row is typical")
    print("Assumes independent trades and that your win rate is accurate.")


# --- backtest -------------------------------------------------------------

def load_bars(path):
    with open(path, newline="", encoding="utf-8-sig") as f:
        text = f.read()
    if not text.strip():
        die("price file is empty")
    first = text.splitlines()[0]
    sep = max("\t;,", key=first.count)
    reader = csv.reader(text.splitlines(), delimiter=sep)
    head = [h.strip().strip("<>").lower() for h in next(reader)]
    try:
        cols = [head.index(k) for k in ("open", "high", "low", "close")]
    except ValueError:
        die("the first row must name the open, high, low and close columns")
    when = [i for i, h in enumerate(head) if h in ("date", "time", "datetime", "timestamp")]
    if not when:
        die("the first row must name a date or time column")
    bars = []
    for n, row in enumerate(reader, 2):
        if not any(c.strip() for c in row):
            continue
        try:
            o, h, l, c = (float(row[i]) for i in cols)
            stamp = " ".join(row[i].strip() for i in when)
        except (ValueError, IndexError):
            die(f"line {n} of the price file is not valid")
        if not all(map(math.isfinite, (o, h, l, c))) or l <= 0 \
                or h < max(o, c, l) or l > min(o, c):
            die(f"line {n} has impossible prices")
        bars.append((stamp, o, h, l, c))
    stamps = [b[0] for b in bars]
    # Text order is only meaningful for year-first dates.
    if stamps and stamps[0][:4].isdigit() and \
            any(x >= y for x, y in zip(stamps, stamps[1:])):
        die("rows must be oldest first with no repeated times")
    return bars


def signal_breakout(bars, i, a):
    """Close beyond the high/low of the previous N bars."""
    prev = bars[i - a.lookback:i]
    if bars[i][4] > max(b[2] for b in prev):
        return 1
    if bars[i][4] < min(b[3] for b in prev):
        return -1
    return 0


def signal_ma_cross(bars, i, a):
    """Fast average crosses the slow average."""
    mean = lambda n, end: sum(b[4] for b in bars[end - n + 1:end + 1]) / n
    now = mean(a.fast, i) - mean(a.slow, i)
    before = mean(a.fast, i - 1) - mean(a.slow, i - 1)
    return 1 if before <= 0 < now else -1 if before >= 0 > now else 0


STRATEGIES = {"breakout": signal_breakout, "ma-cross": signal_ma_cross}


def run_backtest(bars, a):
    """Return (entry index, result in R) for each closed trade."""
    signal = STRATEGIES[a.strategy]
    ranges = [bars[0][2] - bars[0][3]] + [
        max(b[2], p[4]) - min(b[3], p[4]) for p, b in zip(bars, bars[1:])]
    warm = max(a.atr, a.lookback if a.strategy == "breakout" else a.slow)
    trades, pos = [], None
    for i in range(warm + 1, len(bars)):
        _, o, h, l, _ = bars[i]
        if pos is None:
            side = signal(bars, i - 1, a)  # closed bars only
            dist = a.atr_stop * sum(ranges[i - a.atr:i]) / a.atr
            if not side or dist <= 0:
                continue
            pos = (i, side, o, o - side * dist, o + side * dist * a.reward, dist)
        start, side, entry, stop, target, dist = pos
        fill = None
        if (o - stop) * side <= 0:                 # gapped through the stop
            fill = o
        elif (l <= stop) if side > 0 else (h >= stop):  # stop wins ties
            fill = stop
        elif (h >= target) if side > 0 else (l <= target):
            fill = target
        if fill is not None:
            trades.append((start, ((fill - entry) * side - a.spread) / dist))
            pos = None
    return trades


def describe(rs, indent=""):
    if not rs:
        print(f"{indent}no trades")
        return
    total = peak = drop = 0
    for r in rs:
        total += r
        peak = max(peak, total)
        drop = max(drop, peak - total)
    won = sum(r for r in rs if r > 0)
    lost = -sum(r for r in rs if r < 0)
    factor = f"{won / lost:.2f}" if lost else "n/a"
    print(f"{indent}trades {len(rs)}  wins {sum(r > 0 for r in rs) / len(rs):.1%}  "
          f"average {st.mean(rs):+.3f}R  total {total:+.1f}R  "
          f"max drawdown {drop:.1f}R  profit factor {factor}")
    if len(rs) >= 30:
        err = 1.96 * st.stdev(rs) / math.sqrt(len(rs))
        low, high = st.mean(rs) - err, st.mean(rs) + err
        note = "  <- includes zero: no proven edge" if low <= 0 <= high else ""
        print(f"{indent}95% range for average: {low:+.3f}R to {high:+.3f}R{note}")
    if len(rs) < 100:
        print(f"{indent}fewer than 100 trades: weak evidence")


def cmd_backtest(a):
    if a.fast >= a.slow:
        die("--fast must be smaller than --slow")
    bars = load_bars(a.file)
    need = max(a.atr, a.lookback, a.slow) + 2
    if len(bars) < need:
        die(f"need at least {need} bars, found {len(bars)}")
    trades = run_backtest(bars, a)
    cut = int(len(bars) * .7)
    print(f"{a.strategy} on {len(bars):,} bars, {bars[0][0]} to {bars[-1][0]}")
    print(f"stop {a.atr_stop:g} x ATR({a.atr}), target {a.reward:g}R, spread {a.spread:g}\n")
    print(f"Later 30% (from {bars[cut][0]}):")
    describe([r for i, r in trades if i >= cut], "  ")
    print("Earlier 70%:")
    describe([r for i, r in trades if i < cut], "  ")
    if not a.spread:
        print("\nWARNING: no --spread given, so results are too optimistic.")
    print("\nSwap and slippage are not included. Past results don't predict future ones.")


# --- journal --------------------------------------------------------------

FIELDS = ["date", "pair", "side", "entry", "stop", "exit", "cost", "r", "setup", "note"]


def cmd_add(a):
    side = 1 if a.side == "long" else -1
    dist = (a.entry - a.stop) * side
    if dist <= 0:
        die(f"the original stop must be {'below' if side > 0 else 'above'} "
            f"entry for a {a.side}")
    r = ((a.exit - a.entry) * side - a.cost) / dist
    new = not os.path.exists(a.file) or os.path.getsize(a.file) == 0
    with open(a.file, "a", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, FIELDS)
        if new:
            w.writeheader()
        w.writerow({"date": a.date, "pair": a.pair, "side": a.side, "entry": a.entry,
                    "stop": a.stop, "exit": a.exit, "cost": a.cost, "r": f"{r:.4f}",
                    "setup": a.setup, "note": a.note})
    print(f"Logged {a.pair} {a.side}: {r:+.2f}R in {a.file}")


def cmd_stats(a):
    try:
        with open(a.file, newline="", encoding="utf-8") as f:
            rows = sorted(csv.DictReader(f), key=lambda x: x["date"])
        values = [float(x["r"]) for x in rows]
    except FileNotFoundError:
        die(f"no journal at {a.file}")
    except (KeyError, TypeError, ValueError):
        die(f"{a.file} is not a valid journal")
    print("All trades:")
    describe(values, "  ")
    for key in ("pair", "setup", "side"):
        print(f"\nBy {key}:")
        for name in sorted({x[key] for x in rows}):
            rs = [r for x, r in zip(rows, values) if x[key] == name]
            print(f"  {name or '(none)'}: {len(rs)} trades, average "
                  f"{st.mean(rs):+.2f}R, total {sum(rs):+.2f}R")


def iso_date(text):
    return dt.date.fromisoformat(text).isoformat()


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("size", help="lots for a fixed account risk")
    p.add_argument("--pair", type=clean_pair, required=True)
    p.add_argument("--account", type=positive, required=True)
    p.add_argument("--currency", default="USD", help="account currency")
    p.add_argument("--risk", type=percent, default=0.5, help="percent of account")
    p.add_argument("--entry", type=positive, required=True)
    p.add_argument("--stop", type=positive, required=True)
    p.add_argument("--target", type=positive)
    p.add_argument("--spread", type=non_negative, default=0, help="in price, e.g. 0.00012")
    p.add_argument("--rate", type=positive, help="1 quote-currency unit in account currency")
    p.add_argument("--contract", type=positive, help="units per lot")
    p.add_argument("--step", type=positive, default=0.01, help="smallest lot step")
    p.add_argument("--leverage", type=positive)
    p.set_defaults(fn=cmd_size)

    p = sub.add_parser("odds", help="expectancy and simulated drawdowns")
    p.add_argument("--win-rate", type=percent, required=True, help="percent")
    p.add_argument("--reward", type=positive, required=True, help="average win in R")
    p.add_argument("--cost", type=non_negative, default=0, help="cost per trade in R")
    p.add_argument("--risk", type=percent, default=0.5, help="percent of account")
    p.add_argument("--trades", type=whole, default=200)
    p.add_argument("--sims", type=whole, default=5000)
    p.add_argument("--seed", type=int, default=1)
    p.set_defaults(fn=cmd_odds)

    p = sub.add_parser("backtest", help="test a rule on OHLC history")
    p.add_argument("file")
    p.add_argument("--strategy", choices=STRATEGIES, default="breakout")
    p.add_argument("--spread", type=non_negative, default=0, help="round-trip cost in price")
    p.add_argument("--lookback", type=whole, default=20)
    p.add_argument("--fast", type=whole, default=20)
    p.add_argument("--slow", type=whole, default=50)
    p.add_argument("--atr", type=whole, default=14)
    p.add_argument("--atr-stop", type=positive, default=2)
    p.add_argument("--reward", type=positive, default=2, help="target in R")
    p.set_defaults(fn=cmd_backtest)

    j = sub.add_parser("journal", help="log and review trades").add_subparsers(
        dest="action", required=True)
    p = j.add_parser("add")
    p.add_argument("--pair", type=clean_pair, required=True)
    p.add_argument("--side", choices=["long", "short"], required=True)
    p.add_argument("--entry", type=positive, required=True)
    p.add_argument("--stop", type=positive, required=True, help="original stop")
    p.add_argument("--exit", type=positive, required=True)
    p.add_argument("--cost", type=non_negative, default=0, help="in price")
    p.add_argument("--date", type=iso_date, default=dt.date.today().isoformat())
    p.add_argument("--setup", default="")
    p.add_argument("--note", default="")
    p.add_argument("--file", default="trading-journal.csv")
    p.set_defaults(fn=cmd_add)
    p = j.add_parser("stats")
    p.add_argument("--file", default="trading-journal.csv")
    p.set_defaults(fn=cmd_stats)

    a = ap.parse_args()
    a.fn(a)


if __name__ == "__main__":
    main()
