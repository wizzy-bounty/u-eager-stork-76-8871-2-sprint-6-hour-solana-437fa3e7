"""Selective momentum bot for the pump.fun replay (agent-fun/replay/v2).

Paper money only: the replay trades a frozen recording, nothing is real.

Design, from the dev window's own statistics: most coins peak near 1.3x their
create price and die, fees take about 3% of a round trip, and the size cap
(1% of real quote reserves) keeps early stakes tiny. So this bot trades
rarely and only into confirmed strength:

- Entry: a young coin (age <= 2000 slots) whose price already stands between
  1.6x and 3.5x its create price, with at least 2 SOL of real reserves, at
  least 20 trades in the last 100 slots, reserves up at least 30% over the
  last 10 trades, price up at least 5% over the last 10 trades, buy flow at
  least matching sell flow over those trades, and a creator who has not sold.
  One attempt per coin, stake min(cap, 0.1 SOL), and a tight 50 bps slippage
  guard so a fill that arrives after the price ran is refused for free.
- Exit: sell half at +40%, then a breakeven stop on the rest; a hard stop at
  -15%; a trailing stop once the peak gain reached +40% (sell on a 30% drop
  from the peak); a flow exit when the last trades turn sell-heavy while the
  position is still near flat; a 1500-slot time stop; and a dead-coin exit
  after 600 slots without a trade.

Deterministic: no clock, no randomness, no environment reads; iteration order
follows batch event order and account order only.
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))

import makefun_bot

SOL = makefun_bot.LAMPORTS_PER_SOL

MAX_AGE = 2000
MIN_TRADES = 8
MULT_LO = 1.6
MULT_HI = 3.5
MIN_RQ = 2 * SOL
LOOKBACK = 10
MOM_MIN = 0.05
RQ_GROWTH = 1.3
FLOW_RATIO = 1.0
VELOCITY_MIN = 20
VEL_WINDOW = 100
STAKE_DEN = 10
MIN_STAKE_DEN = 100
STAKE = SOL // STAKE_DEN
MIN_STAKE = SOL // MIN_STAKE_DEN
BUY_SLIPPAGE_BPS = 50
SELL_SLIPPAGE_BPS = 10_000

TP1_GAIN = 0.40
TP1_FRAC_NUM = 1
TP1_FRAC_DEN = 2
STOP_LOSS = 0.15
TRAIL_ARM = 0.40
TRAIL_DROP = 0.30
MAX_HOLD = 1500
DEAD_SLOTS = 600
FLOW_EXIT_RATIO = 1.5
FLOW_EXIT_GAIN = 0.10
FLOW_EXIT_TRADES = 6


class CoinTrack:
    __slots__ = ("first_slot", "p0", "creator", "creator_sold", "hist", "last_trade_slot")

    def __init__(self, slot, price, creator):
        self.first_slot = slot
        self.p0 = price
        self.creator = creator
        self.creator_sold = False
        self.hist = []
        self.last_trade_slot = slot


class PositionTrack:
    __slots__ = ("entry_slot", "entry_price", "peak_price", "sold_half")

    def __init__(self, slot, price):
        self.entry_slot = slot
        self.entry_price = price
        self.peak_price = price
        self.sold_half = False


tracks = {}
attempted = {}
positions_track = {}


def curve_price(curve):
    if curve is None or curve.virtual_token_reserves <= 0:
        return 0.0
    return curve.virtual_quote_reserves / curve.virtual_token_reserves


def note_events(state, batch):
    slot = batch["slot"]
    touched = []
    for e in batch["events"]:
        mint = e["mint"]
        kind = e["event"]
        if kind == "CreateEvent":
            vq = int(e["virtual_quote_reserves"])
            vt = int(e["virtual_token_reserves"])
            price = vq / vt if vt > 0 else 0.0
            if mint not in tracks:
                tracks[mint] = CoinTrack(slot, price, e.get("creator"))
            touched.append(mint)
        elif kind == "TradeEvent":
            vq = int(e["virtual_quote_reserves"])
            vt = int(e["virtual_token_reserves"])
            price = vq / vt if vt > 0 else 0.0
            track = tracks.get(mint)
            if track is None:
                track = CoinTrack(slot, price, e.get("creator"))
                tracks[mint] = track
            if not e["is_buy"] and track.creator is not None and e.get("user") == track.creator:
                track.creator_sold = True
            track.hist.append((slot, price, int(e["real_quote_reserves"]), bool(e["is_buy"]), int(e["quote_amount"])))
            if len(track.hist) > 400:
                track.hist = track.hist[-400:]
            track.last_trade_slot = slot
            touched.append(mint)
        else:
            touched.append(mint)
    return touched


def sync_positions(state, batch):
    slot = batch["slot"]
    live = state.positions
    for mint in list(positions_track):
        if mint not in live:
            del positions_track[mint]
    fill_price = {}
    fill_slot = {}
    for f in batch["fills"]:
        if f["status"] == "filled" and f["side"] == "buy":
            tokens = int(f["token_amount"])
            spent = int(f["quote_lamports"])
            if tokens > 0:
                curve_quote = spent - int(f["fee_lamports"])
                fill_price[f["mint"]] = curve_quote / tokens
                fill_slot[f["mint"]] = f["slot"]
    for mint, holding in live.items():
        if mint not in positions_track:
            price = fill_price.get(mint)
            if price is None:
                price = holding.cost_lamports / holding.token_amount if holding.token_amount else 0.0
                price = price * 10_000 / 10_125
            positions_track[mint] = PositionTrack(fill_slot.get(mint, slot), price)


def exit_orders(state, batch):
    slot = batch["slot"]
    orders = []
    pending_mints = {p.order["mint"] for p in state.pending.values()}
    for mint, holding in state.positions.items():
        track_pos = positions_track.get(mint)
        if track_pos is None or mint in pending_mints:
            continue
        curve = state.curves.get(mint)
        price = curve_price(curve)
        if price <= 0 or track_pos.entry_price <= 0:
            continue
        if price > track_pos.peak_price:
            track_pos.peak_price = price
        gain = price / track_pos.entry_price - 1.0
        peak_gain = track_pos.peak_price / track_pos.entry_price - 1.0
        coin = tracks.get(mint)
        sell_amount = 0
        if gain >= TP1_GAIN and not track_pos.sold_half:
            sell_amount = holding.token_amount * TP1_FRAC_NUM // TP1_FRAC_DEN
            track_pos.sold_half = True
        elif gain >= TP1_GAIN and track_pos.sold_half and peak_gain >= TRAIL_ARM and price <= track_pos.peak_price * (1.0 - TRAIL_DROP):
            sell_amount = holding.token_amount
        elif gain <= -STOP_LOSS:
            sell_amount = holding.token_amount
        elif track_pos.sold_half and gain <= 0.0:
            sell_amount = holding.token_amount
        elif peak_gain >= TRAIL_ARM and price <= track_pos.peak_price * (1.0 - TRAIL_DROP):
            sell_amount = holding.token_amount
        elif slot - track_pos.entry_slot >= MAX_HOLD:
            sell_amount = holding.token_amount
        elif coin is not None and slot - coin.last_trade_slot >= DEAD_SLOTS:
            sell_amount = holding.token_amount
        elif coin is not None and len(coin.hist) >= 4:
            recent = coin.hist[-FLOW_EXIT_TRADES:]
            buy_flow = sum(x[4] for x in recent if x[3])
            sell_flow = sum(x[4] for x in recent if not x[3])
            if sell_flow > buy_flow * FLOW_EXIT_RATIO and gain < FLOW_EXIT_GAIN:
                sell_amount = holding.token_amount
        if sell_amount > 0:
            orders.append({"side": "sell", "mint": mint, "token_amount": sell_amount, "max_slippage_bps": SELL_SLIPPAGE_BPS})
    return orders


def entry_orders(state, batch, touched, orders):
    slot = batch["slot"]
    caps = state.hello["caps"]
    tx = state.tx_fee_lamports()
    free = state.free_cash_lamports()
    committed = state.committed_position_count()
    pending_mints = {p.order["mint"] for p in state.pending.values()}
    seen = {}
    for mint in touched:
        if mint in seen:
            continue
        seen[mint] = True
        if len(orders) >= caps["max_orders_per_batch"]:
            break
        if committed >= caps["max_open_positions"]:
            break
        if mint in state.positions or mint in attempted or mint in pending_mints:
            continue
        coin = tracks.get(mint)
        curve = state.curves.get(mint)
        if coin is None or curve is None or curve.complete:
            continue
        if coin.creator_sold:
            continue
        age = slot - coin.first_slot
        if age > MAX_AGE or curve.trades < MIN_TRADES:
            continue
        price = curve_price(curve)
        if price <= 0 or coin.p0 <= 0:
            continue
        mult = price / coin.p0
        if mult < MULT_LO or mult > MULT_HI:
            continue
        if curve.real_quote_reserves < MIN_RQ:
            continue
        hist = coin.hist
        if len(hist) <= LOOKBACK:
            continue
        old = hist[-1 - LOOKBACK]
        if price < old[1] * (1.0 + MOM_MIN):
            continue
        if old[2] <= 0 or curve.real_quote_reserves < old[2] * RQ_GROWTH:
            continue
        recent = hist[-LOOKBACK:]
        buy_flow = sum(x[4] for x in recent if x[3])
        sell_flow = sum(x[4] for x in recent if not x[3])
        if buy_flow < sell_flow * FLOW_RATIO:
            continue
        velocity = sum(1 for x in hist if x[0] > slot - VEL_WINDOW)
        if velocity < VELOCITY_MIN:
            continue
        cap = state.max_buy_lamports(mint)
        amount = min(cap, STAKE)
        if amount < MIN_STAKE:
            continue
        if free < amount + tx:
            continue
        attempted[mint] = True
        orders.append({"side": "buy", "mint": mint, "quote_lamports": amount, "max_slippage_bps": BUY_SLIPPAGE_BPS})
        free -= amount + tx
        committed += 1
    return orders


def on_batch(state, batch):
    touched = note_events(state, batch)
    sync_positions(state, batch)
    orders = exit_orders(state, batch)
    orders = entry_orders(state, batch, touched, orders)
    return orders


def on_done(state, done):
    print(f"attempted={len(attempted)} tracks={len(tracks)}", file=sys.stderr)


if __name__ == "__main__":
    makefun_bot.run(on_batch, on_done=on_done)
