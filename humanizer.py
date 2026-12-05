"""humanizer.py - pacing and a dumbness meter.

dumbness 0..10:
  0  = engine, always the best move
  10 = beginner sloppiness: rook pawns, early queen, knight to the rim, forgets to castle

The safety net is what stops "dumb" from meaning "loses". The meter is clamped
automatically as the position gets sharp, and no move is ever played outside a floor
while we are winning. Dumbness spends accuracy, never the game.
"""
import math

import chess

# seconds per move band, (min, max)
SPEEDS = {
    "instant": (0.2, 0.2),
    "fast": (1.4, 3.0),
    "normal": (3.5, 8.0),
    "slow": (7.0, 16.0),
    "fullpower": (3.5, 8.0),
}

SPEED_LABELS = [
    ("instant", "moves at once - bullet only"),
    ("fast", "1-3 s - blitz"),
    ("normal", "4-8 s - rapid (recommended)"),
    ("slow", "8-16 s - long games"),
    ("fullpower", "ALL CORES, deep search, dumbness 0 - ban risk"),
]

DUMB_LABELS = [
    (0, "engine - always the best move"),
    (2, "strong club player"),
    (4, "decent club player"),
    (6, "weak player - hangs pawns, forgets to castle (default)"),
    (8, "beginner - misses tactics, moves the same piece twice"),
    (10, "maximum stupid, still safe"),
]

PROFILE_DUMB = {"max": 0, "stealth": 3, "human": 5, "club": 7}

SAFE = 120          # under this many centipawns we are not clearly winning: clamp hard
MATES_IGNORED = 8   # from this dumbness a long mate can be missed

# a handful of mainline openings, so the first 10 moves differ from game to game
BOOK = [
    ["e4", "e5", "Nf3", "Nc6", "Bb5", "a6", "Ba4", "Nf6", "O-O", "Be7", "Re1", "b5", "Bb3", "d6"],
    ["e4", "c5", "Nf3", "d6", "d4", "cxd4", "Nxd4", "Nf6", "Nc3", "a6", "Be2", "e5"],
    ["d4", "d5", "c4", "e6", "Nc3", "Nf6", "Bg5", "Be7", "e3", "O-O", "Nf3", "h6"],
    ["d4", "Nf6", "c4", "g6", "Nc3", "Bg7", "e4", "d6", "Nf3", "O-O", "Be2", "e5"],
    ["e4", "e6", "d4", "d5", "Nc3", "Bb4", "e5", "c5", "a3", "Bxc3+", "bxc3", "Ne7"],
    ["e4", "c6", "d4", "d5", "e5", "Bf5", "Nf3", "e6", "Be2", "c5", "O-O", "Nc6"],
    ["d4", "d5", "Nf3", "Nf6", "c4", "e6", "Nc3", "Be7", "Bf4", "O-O", "e3", "c6"],
    ["e4", "e5", "Nc3", "Nf6", "f4", "d5", "fxe5", "Nxe4", "Nf3", "Be7", "d4", "O-O"],
]


class Book:
    """Picks one opening per game; drops out silently when the opponent deviates."""

    def __init__(self, rng, plies=20):
        self.rng = rng
        self.plies = plies
        self.line = []
        self.reset()

    def reset(self):
        self.line = self.rng.choice(BOOK)

    def peek(self, board):
        i = len(board.move_stack)
        if i >= self.plies or i >= len(self.line):
            return None
        try:
            move = board.parse_san(self.line[i])
        except ValueError:
            return None
        return move if move in board.legal_moves else None


def _centrality(sq):
    return 3.5 - (abs(chess.square_file(sq) - 3.5) + abs(chess.square_rank(sq) - 3.5)) / 2.0


def _prior(board, move, rng):
    """Moves a strong human likes: castling, captures, development, central squares."""
    w = 1.0
    pt = board.piece_type_at(move.from_square)
    if board.is_castling(move):
        w *= 1.6
    elif board.is_capture(move):
        w *= 1.3
    if board.gives_check(move):
        w *= 1.12
    if board.fullmove_number <= 10 and pt in (chess.PAWN, chess.KNIGHT, chess.BISHOP):
        w *= 1.0 + 0.06 * _centrality(move.to_square)
    if pt == chess.KING and not board.is_castling(move):
        w *= 0.80
    if pt == chess.ROOK and board.fullmove_number <= 12 and not board.is_capture(move):
        w *= 0.75
    return w * math.exp(rng.gauss(0.0, 0.25))


def _beginner_prior(board, move, rng):
    """Moves a beginner likes: early queen, rook pawns, knights to the rim, shuffling one piece."""
    w = 1.0
    pt = board.piece_type_at(move.from_square)
    if pt == chess.QUEEN and board.fullmove_number <= 8:
        w *= 1.8                                        # early queen sortie
    if pt == chess.PAWN and chess.square_file(move.to_square) in (0, 7):
        w *= 1.5                                        # rook pawn pushes
    if pt == chess.KNIGHT and chess.square_file(move.to_square) in (0, 7):
        w *= 1.4                                        # knight to the rim
    if board.is_castling(move):
        w *= 0.6                                        # forgets to castle
    if pt == chess.KING and not board.is_castling(move):
        w *= 0.6
    if board.is_capture(move):
        w *= 1.2
    if board.gives_check(move):
        w *= 0.9                                        # misses checks
    if board.move_stack and board.peek().to_square == move.from_square:
        w *= 1.4                                        # moves the same piece again
    return w * math.exp(rng.gauss(0.0, 0.3))


def _fmt(sc):
    if sc.is_mate():
        m = sc.mate()
        return f"mate in {m}" if m > 0 else f"mated in {-m}"
    return f"{sc.score() / 100:+.2f}"


def pick(engine, board, dumbness, rng, seconds):
    """Return (move, eval_text, critical). Dumb, but never off the cliff."""
    d = max(0, min(10, int(dumbness)))
    info = engine.analyse(board, chess.engine.Limit(time=seconds), multipv=6,
                          info=chess.engine.INFO_ALL)
    if isinstance(info, dict):
        info = [info]
    cands = []
    for pv in info:
        line = pv.get("pv")
        if not line:
            continue
        sc = pv["score"].pov(board.turn)
        if sc.is_mate():
            value = 100000 - abs(sc.mate()) if sc.mate() > 0 else -100000 + abs(sc.mate())
        else:
            value = sc.score()
        cands.append((line[0], value, sc))
    if not cands:
        raise RuntimeError("engine returned no moves")
    if len(cands) == 1:
        return cands[0][0], _fmt(cands[0][2]), False

    best = max(v for _, v, _ in cands)
    critical = best < 60 or any(c[2].is_mate() and c[2].mate() < 0 for c in cands)

    # ---- safety net ---------------------------------------------------------
    if best < 0:
        d = 0                                       # in trouble: play properly
    elif best < SAFE:
        d = min(d, 2)                               # roughly equal: narrow window
    elif best < 250:
        d = min(d, 4)

    mates = [c for c in cands if c[2].is_mate() and c[2].mate() > 0]
    plain = [c for c in cands if not (c[2].is_mate() and c[2].mate() > 0)]
    if mates:
        shortest = min(c[2].mate() for c in mates)
        missed = (d >= MATES_IGNORED and shortest > 1 and plain
                  and max(v for _, v, _ in plain) >= 200 and rng.random() < 0.35)
        if not missed:                              # take the mate, unless we "don't see" it
            m, _, sc = min(mates, key=lambda c: c[2].mate())
            return m, _fmt(sc), True

    best_plain = max(v for _, v, _ in plain) if plain else best
    window = 10 + 26 * d                            # 0 -> 10cp, 10 -> 270cp
    keep = [c for c in plain if c[1] >= best_plain - window][:8] or plain[:1]

    if rng.random() < 0.10 + 0.03 * d and len(keep) > 1:
        worst = keep[-1]                            # sometimes just play the worst safe move
        return worst[0], _fmt(worst[2]), critical

    t = d / 10.0
    weights = []
    for c in keep:
        w = _prior(board, c[0], rng) ** (1.0 - t) * _beginner_prior(board, c[0], rng) ** t
        weights.append(w * math.exp(-(best_plain - c[1]) / (30 + 25 * d)))
    r = rng.random() * sum(weights)
    acc = 0.0
    for c, w in zip(keep, weights):
        acc += w
        if r <= acc:
            return c[0], _fmt(c[2]), critical
    return keep[-1][0], _fmt(keep[-1][2]), critical


def _complexity(board, move):
    c = min(board.legal_moves.count(), 35) / 35.0
    if move is not None:
        if board.is_capture(move):
            c += 0.35
        if board.gives_check(move):
            c += 0.20
        if board.piece_type_at(move.from_square) == chess.KING:
            c += 0.15
    return c * (0.35 + 0.65 * chess.popcount(board.occupied) / 32.0)


def think_seconds(board, band, rng, move=None, critical=False):
    """Log-normal think time inside the chosen speed band, quick on forced moves."""
    lo, hi = band
    if lo == hi:
        return lo
    capture = move is not None and board.is_capture(move)
    check = move is not None and board.gives_check(move)
    if capture and not check:
        secs = rng.uniform(lo * 0.6, lo * 1.4)
    elif board.legal_moves.count() <= 2:
        secs = rng.uniform(lo * 0.7, lo * 1.5)
    else:
        med = lo + (hi - lo) * min(1.0, _complexity(board, move) / 1.2)
        secs = rng.lognormvariate(math.log(max(0.2, med)), 0.35)
    if critical:
        secs *= 1.4
    return max(lo * 0.5, min(secs, hi * 1.7))