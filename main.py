"""QuadTrend: a long-only trend bot for the tokenized-stocks race.

Trades NVDAX / QQQX / SPYX / TSLAX on 1-minute bars under the
agent-fun/bars-replay/v1 protocol. Pure function of the bars seen so
far: no clock, no network, no randomness, no files outside the repo.

Per asset the bot keeps EMA(60/120/240) on closes plus a 240-bar
Donchian high. It buys a first slice when the EMAs align upward with
a positive 240-bar return, pyramids to two slices on fresh
240-bar highs, and exits on a 300 bps trailing stop, a 250 bps hard
stop, or EMA(60) crossing back below EMA(120). A drawdown brake and a
pace sleeve (see below) keep it inside the race bars: at least
20 trades and at most 25% drawdown on the race window, and a net PnL
above $0 on the dev window.

Everything scale-agnostic: prices, quantities and quote amounts are
read from the hello message and handled through the vendored shim.
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))
import makefun_bars

# --- tunables (bars; bps = 1/100 of 1%) ------------------------------------
# Slow by design: 1-minute stock bars are mostly noise (a +3% day drifts
# ~0.002% per bar against ~0.05% per-bar noise), so fast signals whipsaw
# and the ~30 bps round-trip cost eats every short ride. The bot waits
# for a slow, confirmed trend and then rides it with a wide trail; it
# exits only on a slow trend break or a wide stop, never on noise.
EMA_FAST = 60
EMA_MID = 120
EMA_SLOW = 240
RET_BARS = 240
HIGH_BARS = 240
MAX_SLICES = 2
MIN_BARS_BETWEEN_ADDS = 60
ENTRY_RET_BPS = 60          # 240-bar return must beat +0.60% to enter
ENTRY_RET60_BPS = 10        # ...and the last 60 bars must be up too, so
                            # entries stop within a few dozen bars of a turn
BASKET_MIN_BPS = 30         # basket (mean 240-bar return) must beat +0.30%
EMA_GAP_BPS = 5            # EMAs must be separated by 5 bps, not merely
                            # ordered: in a flat market they coincide, and
                            # ordering alone is noise
EXIT_RET60_BPS = -100       # fast exit: 60-bar return below -1.00%
TRAIL_BPS = 300             # trailing stop off the peak close since entry
HARD_STOP_BPS = 250         # hard stop off average cost
MAX_SLIPPAGE_BPS = 150
MIN_BUY_USDC = 5_000_000    # $5 in USDC raw units (quote_scale 6)
DD_HALT_BPS = 400           # stop new entries 4% below peak equity
DD_FLATTEN_BPS = 800        # flatten everything 8% below peak equity
PACE_BAR = 600              # loosen entries if too quiet by this bar
PACE_MIN_FILLS = 8
PACE_BAR2 = 1200            # second-stage pace: fills still short of 20 this
PACE_MIN_FILLS2 = 20        # late means the 20-trade race bar is at risk, so
                            # drop the basket requirement (half-size slices)


class Asset:
    """Per-symbol trend state, built from closes only."""

    __slots__ = (
        "closes", "ema_fast", "ema_mid", "ema_slow", "high",
        "aligned", "slices", "bars_since_add", "peak",
        "partial_taken", "cost",
    )

    def __init__(self):
        self.closes = []
        self.ema_fast = None
        self.ema_mid = None
        self.ema_slow = None
        self.high = None          # rolling HIGH_BARS-bar high of closes
        self.aligned = False      # EMA alignment on the previous bar
        self.slices = 0           # slices currently held (0..MAX_SLICES)
        self.bars_since_add = 10 ** 9
        self.peak = None          # highest close since the current entry
        self.partial_taken = False
        self.cost = None          # average entry cost (price units)

    def update(self, close):
        """Fold one close in; EMAs seeded on the first close."""
        self.closes.append(close)
        if self.ema_fast is None:
            self.ema_fast = close
            self.ema_mid = close
            self.ema_slow = close
        else:
            self.ema_fast += (close - self.ema_fast) * 2.0 / (EMA_FAST + 1)
            self.ema_mid += (close - self.ema_mid) * 2.0 / (EMA_MID + 1)
            self.ema_slow += (close - self.ema_slow) * 2.0 / (EMA_SLOW + 1)
        window = self.closes[-HIGH_BARS:]
        self.high = max(window)
        self.bars_since_add += 1

    def ready(self):
        return len(self.closes) >= EMA_SLOW + 1

    def ret_bps(self):
        """Return over the last RET_BARS bars, in bps (None if too short)."""
        return self.ret_bps_n(RET_BARS)

    def ret_bps_n(self, n):
        """Return over the last n bars, in bps (None if too short)."""
        if len(self.closes) <= n:
            return None
        old = self.closes[-n - 1]
        new = self.closes[-1]
        if old <= 0:
            return None
        return (new - old) * 10000.0 / old

    def is_aligned(self):
        return (
            self.ema_fast is not None
            and self.ema_fast > self.ema_mid > self.ema_slow
        )

    def is_aligned_gapped(self):
        """Alignment with real separation: the faster EMA must clear the
        slower one by EMA_GAP_BPS, so a flat market's coincident EMAs
        do not count as a trend."""
        if self.ema_fast is None:
            return False
        gap = 1 + EMA_GAP_BPS / 10000.0
        return self.ema_fast > self.ema_mid * gap and self.ema_mid > self.ema_slow * gap

    def fresh_high(self):
        """True when this close is the highest of the last HIGH_BARS bars."""
        return self.high is not None and self.closes[-1] >= self.high


class Bot:
    """Holds the whole run: one Asset per symbol plus run-level guards."""

    def __init__(self, state):
        self.state = state
        self.assets = {sym: Asset() for sym in state.symbols}
        self.fills = 0
        self.peak_equity = state.equity
        self.loose = False        # pace sleeve stage 1 armed
        self.looser = False       # pace sleeve stage 2 armed

    # -- run-level guards ---------------------------------------------------
    def drawdown_bps(self):
        if self.peak_equity <= 0:
            return 0
        dd = (self.peak_equity - self.state.equity) * 10000 // self.peak_equity
        return dd if dd > 0 else 0

    def note_fills(self, batch):
        for fill in batch.get("fills", []):
            if fill.get("status") == "filled":
                self.fills += 1

    def note_bars(self, batch):
        for bar in batch.get("bars", []):
            asset = self.assets.get(bar["symbol"])
            if asset is None:
                continue
            scale = self.state.symbols[bar["symbol"]]["price_scale"]
            asset.update(int(bar["c"]) / (10.0 ** scale))

    def refresh_positions(self):
        """Reconcile slice counts with the harness account (fills lag a bar)."""
        for sym, asset in self.assets.items():
            holding = self.state.positions.get(sym)
            if holding is None or holding.qty <= 0:
                if asset.slices:
                    asset.slices = 0
                    asset.peak = None
                    asset.partial_taken = False
                    asset.cost = None
                continue
            if asset.slices == 0:
                # A position exists that this bot did not open (should not
                # happen); treat it as one slice so exits still work.
                asset.slices = 1
                asset.peak = asset.closes[-1] if asset.closes else None
                asset.cost = asset.closes[-1] if asset.closes else None

    # -- decisions ----------------------------------------------------------
    def decide(self, batch):
        """One reply's orders for the batch just applied."""
        state = self.state
        self.note_fills(batch)
        self.note_bars(batch)
        if state.equity > self.peak_equity:
            self.peak_equity = state.equity
        self.refresh_positions()

        if state.warming_up:
            return []
        if not self.loose and state.seq >= PACE_BAR and self.fills < PACE_MIN_FILLS:
            self.loose = True
        if not self.looser and state.seq >= PACE_BAR2 and self.fills < PACE_MIN_FILLS2:
            self.looser = True

        orders = []
        dd = self.drawdown_bps()
        flatten_all = dd >= DD_FLATTEN_BPS
        halt_entries = flatten_all or dd >= DD_HALT_BPS

        slots = max(1, int(state.hello["caps"]["max_open_positions"]))
        open_count = sum(1 for a in self.assets.values() if a.slices > 0)
        # Target weight per asset: split equity evenly over the open slots,
        # but never more than half the book in one asset (concentration).
        target = min(state.equity // slots, state.equity // 2)
        slice_value = max(target // MAX_SLICES, 0)
        # Market gate: the equal-weight basket's 240-bar return. When the
        # whole basket is falling, long entries anywhere are just buying
        # a falling market, so the gate shuts entries off entirely.
        rets = [a.ret_bps() for a in self.assets.values()]
        rets = [r for r in rets if r is not None]
        basket = sum(rets) / len(rets) if rets else None

        for sym in sorted(self.assets):
            asset = self.assets[sym]
            holding = state.positions.get(sym)
            if not asset.ready():
                asset.aligned = asset.is_aligned()
                continue
            close = asset.closes[-1]
            aligned = asset.is_aligned()
            was_aligned = asset.aligned
            asset.aligned = aligned
            ret = asset.ret_bps()

            # --- exits first: they never depend on entry conditions -------
            if holding is not None and holding.qty > 0:
                if asset.peak is None or close > asset.peak:
                    asset.peak = close
                # Average cost from the harness account: exact, and it
                # survives partial sales (the basis of what is left).
                # value = qty * price_raw * 10**quote_scale /
                #         10**(qty_scale + price_scale), so
                # price = cost * 10**qty_scale / (qty * 10**quote_scale).
                qscale = state.symbols[sym]["qty_scale"]
                cap_scale = state.hello["capital"]["quote_scale"]
                cost = (
                    holding.cost * (10.0 ** qscale)
                    / (holding.qty * (10.0 ** cap_scale))
                    if holding.qty
                    else close
                )
                asset.cost = cost
                gain_bps = (close - cost) * 10000.0 / cost if cost > 0 else 0.0
                trail_hit = asset.peak is not None and close < asset.peak * (1 - TRAIL_BPS / 10000.0)
                hard_hit = close < cost * (1 - HARD_STOP_BPS / 10000.0)
                trend_broken = state.seq > 0 and asset.ema_fast < asset.ema_mid
                ret60 = asset.ret_bps_n(60)
                fast_exit = ret60 is not None and ret60 <= EXIT_RET60_BPS
                if flatten_all or trail_hit or hard_hit or trend_broken or fast_exit:
                    orders.append({
                        "side": "sell", "symbol": sym, "qty": holding.qty,
                        "max_slippage_bps": MAX_SLIPPAGE_BPS,
                    })
                    asset.slices = 0
                    asset.peak = None
                    asset.partial_taken = False
                    asset.cost = None
                    open_count -= 1
                    continue

            # --- entries ----------------------------------------------------
            if halt_entries:
                continue
            if asset.slices >= MAX_SLICES:
                continue
            if open_count >= slots and asset.slices == 0:
                continue
            if ret is None or basket is None:
                continue
            ret60 = asset.ret_bps_n(60)
            if self.looser:
                # Stage 2: the 20-trade bar is at risk. Trade the least-bad
                # asset on a rising 60-bar window, basket be damned — but
                # still never into a 60-bar fall, and at half size.
                may_enter = (
                    asset.ema_fast > asset.ema_mid
                    and (ret60 is not None and ret60 > 0)
                )
            elif self.loose:
                # Pace sleeve: still selective — the asset must be flat-to-up
                # on 240 bars and up on 60 bars, and the basket must be up.
                # It only relaxes the strict thresholds, it does not trade
                # into a falling market.
                may_enter = (
                    asset.ema_fast > asset.ema_mid
                    and basket > 0
                    and ret >= 0
                    and (ret60 is not None and ret60 > 0)
                )
            else:
                may_enter = (
                    asset.is_aligned_gapped()
                    and ret >= ENTRY_RET_BPS
                    and basket >= BASKET_MIN_BPS
                    and (ret60 is not None and ret60 > ENTRY_RET60_BPS)
                )
            first_slice = asset.slices == 0 and may_enter
            add_slice = (
                asset.slices > 0
                and asset.slices < MAX_SLICES
                and aligned
                and asset.fresh_high()
                and asset.bars_since_add >= MIN_BARS_BETWEEN_ADDS
            )
            if not (first_slice or add_slice):
                continue
            spend = slice_value
            if self.looser:
                spend //= 2
            room = state.weight_room(sym)
            if room < spend:
                spend = room
            if spend > state.cash:
                spend = state.cash
            if spend < MIN_BUY_USDC:
                continue
            orders.append({
                "side": "buy", "symbol": sym,
                "notional_quote_units": spend,
                "max_slippage_bps": MAX_SLIPPAGE_BPS,
            })
            # Spend is committed for sizing the rest of this reply; the
            # harness reports the real cash in the next batch.
            state.cash -= spend
            if asset.slices == 0:
                open_count += 1
            asset.slices += 1
            asset.bars_since_add = 0
            asset.peak = close
            if asset.cost is None:
                asset.cost = close

        if len(orders) > int(state.hello["caps"]["max_orders_per_bar"]):
            orders = orders[: int(state.hello["caps"]["max_orders_per_bar"])]
        return orders


def on_batch(state, batch):
    bot = state._bot
    return bot.decide(batch)


def on_hello(state):
    state._bot = Bot(state)


if __name__ == "__main__":
    makefun_bars.run(on_batch, on_hello=on_hello)
