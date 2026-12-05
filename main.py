"""
main.py - watches your chess board, asks Stockfish for the best move, and highlights it.

Starts a control window: pick a speed, drag the dumbness slider, press Start. The overlay
draws a BLUE frame on the square to move FROM and a GREEN frame on the square to move TO,
plus a small label above the board (move + evaluation). Frames sit on square edges only, so
they never get mistaken for pieces.

The TO square stays GREY with a countdown until it is time to move, then turns green and
pulses - that is what keeps the timing from looking like a machine.

Dumbness (0-10) is how sloppy the moves look. It is clamped automatically when the position
gets sharp, so a dumb move is only ever a *safe* dumb move.

Full power runs the engine flat out (all cores, big hash, deep search, dumbness 0) and puts a
red warning on the overlay and in the window: full power means near-100% accuracy, which is
the setting most likely to get an account accuracy-banned.

Headless: python main.py --nogui
"""
import argparse
import math
import os
import random
import shutil
import signal
import sys
import time

import chess
import chess.engine
import cv2
import numpy as np
from PySide6.QtCore import QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QImage, QPainter, QPen, QPixmap, QPolygonF
from PySide6.QtWidgets import (QApplication, QCheckBox, QComboBox, QFileDialog, QGroupBox, QHBoxLayout,
                               QLabel, QPushButton, QSlider, QTextEdit, QVBoxLayout, QWidget)

import humanizer
from chessvision import (DIFF_THRESH, SQ, START_OCC, START_POSITION, START_UNION, read_tones, board_colors, classify_square,
                         display_to_square, find_board_generic, grab_region, grid_homography,
                         learn_params, learn_theme, load_calibration, load_themes, looks_flipped,
                         open_screen, read_highlights, read_occupancy, read_position, save_theme,
                         split_squares, theme_from_calibration)

MARGIN_TOP = 36        # px above the board reserved for the text label
MARGIN_WARN = 64       # ...and for the label plus the full-power warning
SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
THEME_DIR = os.path.join(SCRIPT_DIR, "themes")   # board/piece styles the script has learned
RESYNC_TICKS = 6       # still frames before giving up on move-tracking and re-reading from scratch
PREVIEW = 200          # px size of the board preview thumbnail


# ----------------------------------------------------------------------------- overlay
class Overlay(QWidget):
    def __init__(self, region, quad, flip, hide_to=False):
        super().__init__()
        W = Qt.WindowType
        self.setWindowFlags(W.FramelessWindowHint | W.WindowStaysOnTopHint | W.Tool
                            | W.WindowTransparentForInput)       # clicks pass straight through
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WidgetAttribute.WA_MacAlwaysShowToolWindow)
        self.flip = flip
        self.hide_to = hide_to
        self.frm = self.to = None
        self.text = ""
        self.deadline = self.started = None
        self.critical = False
        self.warn = False
        self.margin = MARGIN_TOP
        self._region = self._quad = None
        self._clock = QTimer(self)
        self._clock.timeout.connect(self._tick_clock)
        self._clock.start(100)
        self.set_region(region, quad)

    def set_region(self, region, quad):
        """(Re)position the overlay over the board - called again if the board is found elsewhere."""
        self._region, self._quad = region, quad
        left, top, w, h = region
        self.setGeometry(left, top - self.margin, w, h + self.margin)
        if quad is None:
            quad = np.float32([[0, 0], [w, 0], [w, h], [0, h]])
        q = np.float32(quad) + np.float32([0, self.margin])   # corners in this widget's coordinates
        self.H = grid_homography(q)                          # board grid units -> widget points
        self.cell = float(cv2.contourArea(q.reshape(-1, 1, 2))) ** 0.5 / 8
        self.update()

    def set_flip(self, flip):
        self.flip = flip
        self.update()

    def set_warn(self, on):
        """Show the full-power ban warning strip, and make room for it."""
        if on == self.warn:
            return
        self.warn = on
        self.margin = MARGIN_WARN if on else MARGIN_TOP
        if self._region is not None:
            self.set_region(self._region, self._quad)
        self.update()

    def _tick_clock(self):
        if self.deadline is not None:
            self.update()

    def set_state(self, text, frm=None, to=None):
        self.text, self.frm, self.to = text, frm, to
        self.deadline = self.started = None
        self.update()

    def set_plan(self, text, frm, to, seconds, critical):
        now = time.time()
        self.text, self.frm, self.to = text, frm, to
        self.started, self.deadline, self.critical = now, now + seconds, critical
        self.update()

    def clear_plan(self):
        self.set_state("")

    def _square_poly(self, sq, inset):
        """Polygon (widget coords) for a square, shrunk by `inset` grid units. Follows the
        board's perspective, so it works for skewed boards too."""
        f, r = chess.square_file(sq), chess.square_rank(sq)
        col = 7 - f if self.flip else f
        row = r if self.flip else 7 - r
        i = inset
        grid = np.float32([[[col + i, row + i], [col + 1 - i, row + i],
                            [col + 1 - i, row + 1 - i], [col + i, row + 1 - i]]])
        out = cv2.perspectiveTransform(grid, self.H)[0]
        return QPolygonF([QPointF(float(x), float(y)) for x, y in out])

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        t = max(2.0, self.cell * 0.05)                    # frame thickness (points)
        inset = (t / 2) / self.cell                       # so the stroke hugs the square edge

        ready, left, frac = True, 0.0, 0.0
        if self.deadline is not None:
            left = self.deadline - time.time()
            ready = left <= 0
            total = max(0.05, self.deadline - self.started)
            frac = max(0.0, min(1.0, 1.0 - left / total))

        if self.frm is not None:                          # FROM square: always shown, always blue
            pen = QPen(QColor(0, 170, 255))
            pen.setWidthF(t)
            pen.setJoinStyle(Qt.PenJoinStyle.MiterJoin)
            p.setPen(pen)
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawPolygon(self._square_poly(self.frm, inset))

        if self.to is not None and not (self.hide_to and not ready):
            if ready:                                     # TO square: grey until it is time to move
                pulse = 1.0 + 0.55 * abs(math.sin(time.time() * 4.5))
                pen = QPen(QColor(0, 235, 110))
                pen.setWidthF(t * (1.9 if self.critical else 1.0) * pulse)
            else:
                pen = QPen(QColor(155, 155, 155))
                pen.setWidthF(t)
            pen.setJoinStyle(Qt.PenJoinStyle.MiterJoin)
            p.setPen(pen)
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawPolygon(self._square_poly(self.to, inset))

        if self.deadline is not None:                     # think-time bar
            bar = QRectF(0, self.margin - 4, self.width(), 3)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(60, 60, 60, 200))
            p.drawRect(bar)
            p.setBrush(QColor(0, 235, 110) if ready else QColor(0, 170, 255))
            p.drawRect(QRectF(bar.left(), bar.top(), bar.width() * frac, bar.height()))

        if self.text:
            label = self.text
            if self.deadline is not None:
                label = f"{self.text}   PLAY" if ready else f"{self.text}   wait {left:.1f}s"
            font = QFont()
            font.setPointSize(15)
            font.setBold(True)
            p.setFont(font)
            width = p.fontMetrics().horizontalAdvance(label) + 24
            pill = QRectF(0, 2, width, 30)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(20, 20, 20, 210))
            p.drawRoundedRect(pill, 8, 8)
            p.setPen(QColor(255, 255, 255))
            p.drawText(pill, Qt.AlignmentFlag.AlignCenter, label)

        if self.warn:                                     # full power = ban risk
            wf = QFont()
            wf.setPointSize(11)
            wf.setBold(True)
            p.setFont(wf)
            wt = "FULL POWER - high accuracy, ban risk"
            ww = p.fontMetrics().horizontalAdvance(wt) + 20
            wp = QRectF(0, 34 if self.text else 2, ww, 22)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(190, 45, 45, 225))
            p.drawRoundedRect(wp, 6, 6)
            p.setPen(QColor(255, 255, 255))
            p.drawText(wp, Qt.AlignmentFlag.AlignCenter, wt)


# ----------------------------------------------------------------------- board helpers
def as_tuple(board):
    """python-chess board -> tuple of 64 symbols, same format the vision code returns."""
    return tuple(p.symbol() if (p := board.piece_at(s)) else None for s in range(64))


def castling_possible(pieces):
    """Which castling rights are still *possible* given king/rook home squares."""
    r = set()
    if pieces[chess.E1] == "K":
        if pieces[chess.H1] == "R": r.add("K")
        if pieces[chess.A1] == "R": r.add("Q")
    if pieces[chess.E8] == "k":
        if pieces[chess.H8] == "r": r.add("k")
        if pieces[chess.A8] == "r": r.add("q")
    return r


def build_board(pieces, turn, rights, ep=None):
    b = chess.Board(None)
    for sq, sym in enumerate(pieces):
        if sym:
            b.set_piece_at(sq, chess.Piece.from_symbol(sym))
    b.turn = turn
    b.set_castling_fen("".join(c for c in "KQkq" if c in rights) or "-")
    b.ep_square = ep
    return b


def could_have_moved(pieces, f, t):
    """Could the piece now standing on t have just moved there from the empty square f?"""
    sym = pieces[t]
    if not sym or pieces[f]:
        return False
    piece = chess.Piece.from_symbol(sym)
    b = chess.Board(None)
    for sq, s in enumerate(pieces):
        if s and sq != t:
            b.set_piece_at(sq, chess.Piece.from_symbol(s))
    b.set_piece_at(f, piece)
    b.turn = piece.color
    df = abs(chess.square_file(f) - chess.square_file(t))
    dr = chess.square_rank(t) - chess.square_rank(f)
    if piece.piece_type == chess.PAWN and df == 1 and dr == (1 if piece.color else -1):
        return True                                   # capture (target looks empty here)
    if piece.piece_type == chess.KING and df == 2 and dr == 0:
        return True                                   # castling
    try:
        return b.is_pseudo_legal(chess.Move(f, t))
    except Exception:
        return False


def last_move_candidates(pieces, hl):
    """Pair up highlighted squares into (from, to). The site highlights the last move, but
    ALSO the square you have selected, so we only accept a pair where the piece on the
    'to' square could really have come from the empty 'from' square."""
    empties = [s for s in hl if not pieces[s]]
    occupied = [s for s in hl if pieces[s]]
    return [(f, t) for f in empties for t in occupied if could_have_moved(pieces, f, t)]


def turn_from_candidates(pieces, cands):
    """Side to move = the opposite of whoever made the last move. None if unclear."""
    movers = {pieces[t].isupper() for f, t in cands}
    return (not movers.pop()) if len(movers) == 1 else None      # chess.WHITE is True


def ep_from_candidates(pieces, cands):
    """En-passant square if the last move was a two-square pawn push."""
    for f, t in cands:
        if pieces[t] in ("P", "p") and chess.square_file(f) == chess.square_file(t) \
                and abs(chess.square_rank(f) - chess.square_rank(t)) == 2:
            return chess.square(chess.square_file(f), (chess.square_rank(f) + chess.square_rank(t)) // 2)
    return None


def _ep_after(board, move):
    """En-passant square created by `move` (must be called BEFORE pushing it)."""
    if board.piece_type_at(move.from_square) == chess.PAWN \
            and abs(chess.square_rank(move.from_square) - chess.square_rank(move.to_square)) == 2:
        return (move.from_square + move.to_square) // 2
    return None


def plies_to(board, target):
    """(1 or 2, ep_square) if `target` is reachable in that many legal plies, else None."""
    target_map = {sq: chess.Piece.from_symbol(sym) for sq, sym in enumerate(target) if sym}
    target_occ = 0
    for sq in target_map:
        target_occ |= 1 << sq

    def is_target():
        return board.occupied == target_occ and board.piece_map() == target_map   # cheap check first

    survivors = []
    for m in list(board.legal_moves):
        ep = _ep_after(board, m)
        board.push(m)
        hit = is_target()
        board.pop()
        if hit:
            return 1, ep
        survivors.append(m)
    for m1 in survivors:          # opponent may have replied before we looked
        board.push(m1)
        for m2 in list(board.legal_moves):
            ep = _ep_after(board, m2)
            board.push(m2)
            hit = is_target()
            board.pop()
            if hit:
                board.pop()
                return 2, ep
        board.pop()
    return None


# ---------------------------------------------------------------------------- assistant
class Assistant:
    def __init__(self, args, calib, overlay, engine, log=None, on_frame=None):
        self.args, self.overlay, self.engine = args, overlay, engine
        self.log = log or print
        self.on_frame = on_frame
        self.band = humanizer.SPEEDS[args.speed]
        self.flip = args.flip
        self.themes = load_themes(THEME_DIR)            # styles learned in earlier sessions
        self.theme, self.region, self.quad = None, None, None
        self.templates = self.thresh = self.light = self.dark = None
        self.thr = DIFF_THRESH
        self.last_status = None
        self.sq_cache = {}
        self.mode, self.params = None, None      # mode: 'track' (from the start) or 'read' (piece shapes)
        self.game, self.hist, self.lost, self.occ_cache = None, [], 0, {}
        if calib is not None:                           # an old calibration.npz still works
            legacy = theme_from_calibration(calib)
            self.themes.append(legacy)
            self.set_theme(legacy)
            self.region, self.quad = calib["region"], calib["quad"]
        self.auto_flip = not (args.flip or args.no_flip)
        self.sct = open_screen()
        self.base, self.turn, self.rights, self.ep = None, chess.WHITE, set(), None
        self.last_debug = 0.0
        self.prev_small, self.static, self.moving = None, 0, 0
        self.pending, self.bad, self.last_reloc = None, 0, 0.0
        self.said_where = False
        self.rng = random.Random()
        self.book = humanizer.Book(self.rng)

    @property
    def me(self):
        """Which side the suggestions are for. 'auto' = whoever is at the bottom of the board."""
        if self.args.color == "both":
            return None
        if self.args.color == "auto":
            return chess.BLACK if self.flip else chess.WHITE
        return chess.WHITE if self.args.color == "white" else chess.BLACK

    def tick(self):
        if self.region is None:                         # haven't found the board yet
            self.locate()
            return
        img = grab_region(self.sct, self.region, self.quad)
        if self.on_frame is not None:
            self.on_frame(img)
        gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
        # compare only square interiors: the overlay frames sit on the edges, so this keeps the
        # still-frame detector from being fooled by the pulsing countdown
        small = np.ascontiguousarray(
            cv2.resize(gray, (64, 64), interpolation=cv2.INTER_AREA)
            .reshape(8, 8, 8, 8)[:, :, 1:7, 1:7].reshape(48, 48))
        if self.prev_small is not None and \
                np.count_nonzero(np.abs(small.astype(np.int16) - self.prev_small) > 12) < 5:
            self.static += 1                    # screen identical to the last check
        else:
            self.static, self.moving, self.pending = 0, self.moving + 1, None
        self.prev_small = small
        # Only do the (expensive) reading once the board has stopped changing (no animations,
        # no half-dragged pieces) - and not at all while nothing is happening.
        if self.static == 1 or self.moving >= 12 or (self.lost and self.static in (4, 10, 20)):   # retry while lost
            self.moving = 0
            self.process(img)
        elif self.static == RESYNC_TICKS and self.pending is not None:
            self.resync(*self.pending)          # position jumped (new game, takeback...)
            self.pending = None

    def process(self, img):
        # A starting position on screen = a new game: learn how to see the pieces, restart tracking.
        if self.mode != "track" or self.params is None or self.lost >= 2:
            params, _ = learn_params(img)
            if params is not None:
                if self.mode == "track" and not self.game.move_stack:
                    self.params, self.lost, self.occ_cache = params, 0, {}    # still at the start: just refresh
                    return
                self.start_tracking(params, img)
                return
        elif self.is_new_game(img):
            return
        if self.mode == "track":
            self.process_track(img)
        else:
            self.process_recognition(img)

    # ---- tracking mode: assume the standard start, follow the game move by move -----------
    @staticmethod
    def union_of(tones):
        u = 0
        for s, t in enumerate(tones):
            if t is not None:
                u |= 1 << s
        return u

    def start_tracking(self, params, img=None):
        self.params = params
        self.flip = params["flip"]
        self.overlay.set_flip(self.flip)
        self.occ_cache = {}
        self.game = chess.Board()
        self.hist = [self.game.occupied]
        self.mode, self.lost, self.base = "track", 0, None
        self.book.reset()
        self.last_status = None
        side = {chess.WHITE: "White", chess.BLACK: "Black", None: "both sides"}[self.me]
        self.log(f"Tracking this game from the starting position - suggestions for {side}.")
        if img is not None and len(self.themes) < 6 and not self.known_style(img):   # keep shapes for joining mid-game later
            try:
                theme, _ = learn_theme(img)
                if theme is not None:
                    self.log(f"Also saved this board style ({save_theme(theme, THEME_DIR)}).")
                    self.themes.append(theme)
            except Exception:
                pass
        self.suggest()

    def known_style(self, img):
        """Do we already have a saved style with this board's colours (or that reads it)?"""
        light, dark = board_colors(img)
        for t in self.themes:
            if t.get("light_bg") is not None and \
                    max(float(np.abs(light - t["light_bg"]).max()), float(np.abs(dark - t["dark_bg"]).max())) <= 40:
                return True
        return self.pick_theme(img) is not None

    def is_new_game(self, img):
        """Tracking mode: has the board gone back to the starting position (a new game)?"""
        if not self.game.move_stack:
            return False
        p = self.params
        tones = read_tones(img, p["thr"], p["feature"], self.flip, self.occ_cache)
        if self.union_of(tones) != START_UNION:
            return False
        params, _ = learn_params(img, max_err=0)          # re-learn: the colours/orientation may differ
        if params is None:
            return False
        self.start_tracking(params, img)
        return True

    def color_cost(self, board, tones, cut):
        """How badly do the observed brightnesses disagree with the pieces' colours on this board?
        (Only used to choose between moves that leave the same squares occupied, e.g. which of two
        pieces was captured. A piece that is always misread costs the same for every candidate.)"""
        cost = 0.0
        for sq in chess.scan_forward(board.occupied):
            t = tones[sq]
            if t is not None and (t > cut) != bool(board.color_at(sq)):
                cost += abs(t - cut)
        return cost

    def find_moves(self, union, tones, cut):
        """1-2 legal moves (queen for promotions) that leave exactly the observed squares occupied.
        If several do, the one whose piece colours best fit what we see."""
        game = self.game

        def legal():
            return [mv for mv in game.legal_moves if mv.promotion in (None, chess.QUEEN)]

        found = []
        first = legal()
        for m1 in first:
            game.push(m1)
            if game.occupied == union:
                found.append(([m1], self.color_cost(game, tones, cut)))
            game.pop()
        if not found:                                      # the reply may already have been played
            for m1 in first:
                game.push(m1)
                for m2 in legal():
                    game.push(m2)
                    if game.occupied == union:
                        found.append(([m1, m2], self.color_cost(game, tones, cut)))
                    game.pop()
                game.pop()
        return min(found, key=lambda f: f[1])[0] if found else None

    def process_track(self, img):
        p = self.params
        tones = read_tones(img, p["thr"], p["feature"], self.flip, self.occ_cache)
        union = self.union_of(tones)
        if union == self.game.occupied:
            self.lost = 0
            return
        for k in range(len(self.hist) - 2, -1, -1):      # a take-back?
            if self.hist[k] == union:
                while len(self.game.move_stack) > k:
                    self.game.pop()
                del self.hist[k + 1:]
                self.lost = 0
                self.log("  (move taken back)")
                self.suggest()
                return
        moves = self.find_moves(union, tones, p["cut"])
        if moves:
            sans = []
            for mv in moves:
                sans.append(self.game.san(mv))
                self.game.push(mv)
                self.hist.append(self.game.occupied)
            self.log("  moves: " + " ".join(sans))
            self.lost = 0
            self.suggest()
            return
        self.lost += 1                                   # can't explain it: misread, or the board moved
        if self.lost >= 3:
            if self.theme is not None:                   # fall back to reading the piece shapes
                self.mode, self.base = "read", None
                self.process_recognition(img)
            else:
                self.waiting("Lost track of the game - start a new game and I'll follow it from the start")
        else:
            self.note_bad()

    def current_board(self):
        if self.mode == "track":
            return self.game
        return build_board(self.base, self.turn, self.rights, self.ep)

    # ---- recognition mode: read piece shapes (needed when joining a game in progress) ---------
    def process_recognition(self, img):
        if self.theme is None:
            self.waiting("Waiting for a new game - I follow games from the starting position")
            return
        if self.light is not None:              # did the board's colours change? (new theme / background)
            l, d = board_colors(img)
            if max(float(np.abs(l - self.light).max()), float(np.abs(d - self.dark).max())) > 45:
                self.note_bad()
                return
        pieces = read_position(img, self.templates, self.thresh, self.flip, self.sq_cache, self.thr)
        if pieces is None:                      # some square is not a recognisable piece
            if self.args.debug:
                self.report_unreadable(img)
            self.note_bad()
            return
        if pieces == self.base:
            self.bad = 0
            return
        hl = read_highlights(img, self.light, self.dark, self.flip)
        if self.args.debug:
            self.log("  last-move highlight: " +
                     (", ".join(sorted(chess.square_name(s) for s in hl)) or "none"))
        if not any(build_board(pieces, t, set()).is_valid() for t in (True, False)):
            self.note_bad()                     # reads fine square by square but is not legal chess
        else:
            self.bad = 0
        if self.base is None:
            self.resync(pieces, hl)
        elif not self.advance(pieces, hl):
            self.pending = (pieces, hl)

    def note_bad(self):
        """Garbage readings usually mean the board moved, or its style changed: look again."""
        self.bad += 1
        if self.bad >= 1 and self.locate():
            self.bad = 0
            self.prev_small, self.static = None, 0      # re-read with the new region/style

    # ---- finding the board and its style, with no manual calibration ------------------
    def set_theme(self, theme):
        self.theme = theme
        self.templates, self.thresh = theme["templates"], theme["thresh"]
        self.thr = theme.get("thr", DIFF_THRESH)
        self.light, self.dark = theme.get("light_bg"), theme.get("dark_bg")
        self.sq_cache.clear()

    def apply_region(self, region):
        self.region, self.quad = region, None
        self.overlay.set_region(region, None)
        self.sq_cache.clear()
        self.occ_cache = {}
        self.prev_small, self.static = None, 0

    def waiting(self, text):
        if text != self.last_status:
            self.last_status = text
            self.log(text)
        self.overlay.set_state(text)

    def pick_theme(self, img):
        """A saved style that reads this board as a legal chess position (closest colours first)."""
        light, dark = board_colors(img)

        def dist(t):
            if t.get("light_bg") is None or t.get("dark_bg") is None:
                return 1e9
            return max(float(np.abs(light - t["light_bg"]).max()), float(np.abs(dark - t["dark_bg"]).max()))

        for t in sorted(self.themes, key=dist):
            pieces = read_position(img, t["templates"], t["thresh"], False, thr=t.get("thr", DIFF_THRESH))
            if pieces is not None and any(build_board(pieces, turn, set()).is_valid() for turn in (True, False)):
                return t
        return None

    def locate(self):
        """Find the board anywhere on screen (any theme). Returns True if its place or style changed."""
        if time.time() - self.last_reloc < (3.0 if self.region else 1.5):
            return False
        self.last_reloc = time.time()
        mon = self.sct.monitors[1]
        shot = np.array(self.sct.grab(mon))[:, :, :3]
        scale = shot.shape[1] / mon["width"]                   # Retina: pixels per point
        found = find_board_generic(cv2.resize(shot, None, fx=0.5, fy=0.5, interpolation=cv2.INTER_AREA))
        if found is None:
            if self.region is None:
                self.waiting("Looking for a chess board on screen...")
            return False
        x, y, side = (v * 2 / scale for v in found)
        region = [mon["left"] + int(round(x)), mon["top"] + int(round(y)), int(round(side)), int(round(side))]
        if self.region is not None and self.quad is None and \
                max(abs(a - b) for a, b in zip(region, self.region)) <= max(4, int(0.012 * self.region[2])):
            region = list(self.region)                         # same place, just edge-detection jitter
        changed = region != self.region or self.quad is not None
        if changed:
            self.apply_region(region)
            self.last_status = None
            self.overlay.set_state("")
            self.log(f"Board found at {region}.")
        img = grab_region(self.sct, region, None)
        theme = self.pick_theme(img)                           # saved piece shapes, for joining mid-game
        if theme is not None and theme is not self.theme:
            if self.mode == "read":
                self.base, self.pending = None, None
            self.set_theme(theme)
            changed = True
        elif theme is not None:
            self.light, self.dark = board_colors(img)
        return changed

    def report_unreadable(self, img):
        """--debug helper: list unreadable squares and save two pictures (every 3 s)."""
        if time.time() - self.last_debug < 3:
            return
        self.last_debug = time.time()
        out = cv2.resize(img, None, fx=2, fy=2)
        bad = []
        for r, c, sq in split_squares(img):
            if classify_square(sq, self.templates, self.thresh, self.thr) == "?":
                name = chess.square_name(display_to_square(r, c, self.flip))
                bad.append(name)
                x, y = c * SQ * 2, r * SQ * 2
                cv2.rectangle(out, (x + 3, y + 3), (x + 2 * SQ - 3, y + 2 * SQ - 3), (0, 0, 255), 3)
                cv2.putText(out, name, (x + 8, y + 2 * SQ - 10), cv2.FONT_HERSHEY_SIMPLEX, 0.8, (0, 0, 255), 2)
        for i in range(9):
            cv2.line(out, (i * SQ * 2, 0), (i * SQ * 2, 8 * SQ * 2), (0, 200, 0), 1)
            cv2.line(out, (0, i * SQ * 2), (8 * SQ * 2, i * SQ * 2), (0, 200, 0), 1)
        cv2.imwrite("debug_board.png", out)
        left, top, w, h = self.region
        raw = np.array(self.sct.grab({"left": left, "top": top, "width": w, "height": h}))[:, :, :3]
        cv2.imwrite("debug_capture.png", raw)
        self.log("Can't read squares: " + ", ".join(bad))
        if len(bad) >= 8:
            self.log("  -> That many bad squares usually means something other than your board is in the")
            self.log("     capture box (another tab, a window on top, or the board moved). Make sure the")
            self.log("     chess board is visible, uncovered, and in the same place as when you calibrated.")
        if not self.said_where:
            self.said_where = True
            self.log(f"  Saved debug_board.png and debug_capture.png in: {os.getcwd()}")
            self.log(f"  Capture box (points): {self.region}   raw image size (px): {raw.shape[1]}x{raw.shape[0]}")

    def advance(self, pieces, hl):
        """Explain the new position as 1-2 legal moves from the last known one."""
        if not any(build_board(self.base, t, self.rights).is_valid() for t in (True, False)):
            self.resync(pieces, hl)             # last reading was garbage - start over
            return True
        for turn in (self.turn, not self.turn):     # second try fixes a wrong turn guess
            board = build_board(self.base, turn, self.rights, self.ep if turn == self.turn else None)
            if not board.is_valid():
                continue
            found = plies_to(board, pieces)
            if found:
                n, ep = found
                self.turn = turn if n == 2 else (not turn)
                self.ep = ep
                cands = last_move_candidates(pieces, hl)
                ht = turn_from_candidates(pieces, cands)
                if ht is not None:              # the highlighted last move is the most reliable clue
                    self.turn = ht
                    self.ep = ep_from_candidates(pieces, cands)
                self.base = pieces
                self.rights &= castling_possible(pieces)
                self.suggest()
                return True
        return False

    def resync(self, pieces, hl):
        if self.auto_flip and looks_flipped(pieces):      # board is upside down vs our guess
            self.flip = not self.flip
            self.overlay.set_flip(self.flip)
            pieces = pieces[::-1]                         # rotate 180 degrees: square s -> 63 - s
            hl = {63 - s for s in hl}
            self.log("Board orientation: " + ("BLACK at the bottom" if self.flip else "WHITE at the bottom"))
        self.base = pieces
        cands = last_move_candidates(pieces, hl)
        ht = turn_from_candidates(pieces, cands)
        if pieces == START_POSITION:
            self.turn = chess.WHITE
            self.book.reset()
        elif ht is not None:
            self.turn = ht
        else:
            self.turn = self.me if self.me is not None else chess.WHITE
        self.rights = castling_possible(pieces)
        if pieces != START_POSITION and self.args.castling != "auto":
            self.rights &= set(self.args.castling.replace("-", ""))
        self.ep = ep_from_candidates(pieces, cands) if ht is not None else None
        if not build_board(self.base, self.turn, self.rights, self.ep).is_valid():
            self.turn = not self.turn
            self.ep = None
        self.suggest()

    def suggest(self):
        board = self.current_board()
        self.log(board.fen())
        if not board.is_valid():
            self.overlay.set_state("Can't read board")
            self.log("  -> That isn't a legal chess position, so the board was misread. I'll look for the board")
            self.log("     again; if you changed the board/piece style, start a new game and I'll learn it.")
        elif board.is_game_over():
            self.overlay.set_state("Game over")
        elif self.me is not None and board.turn != self.me:
            self.overlay.set_state("Opponent's move...")
        else:
            self.overlay.set_state("")                    # drop the previous move's frames
            move = self.book.peek(board)
            if move is not None:                          # book: quick, and different every game
                text = board.san(move)
                lo, hi = self.band
                secs = lo if lo == hi else self.rng.uniform(lo, max(lo + 0.4, lo * 1.8))
                self.log("  book: " + text)
                self.overlay.set_plan(text, move.from_square, move.to_square, secs, False)
                return
            rough = humanizer.think_seconds(board, self.band, self.rng)
            budget = max(0.3, min(self.args.time, rough * 0.7))
            move, ev, critical = humanizer.pick(self.engine, board, self.args.dumbness, self.rng, budget)
            secs = humanizer.think_seconds(board, self.band, self.rng, move, critical)
            text = f"{board.san(move)}   {ev}"
            self.log("  best: " + text + f" ({secs:.1f}s{', critical' if critical else ''})")
            self.overlay.set_plan(text, move.from_square, move.to_square, secs, critical)


# ------------------------------------------------------------------------- control panel
class ControlPanel(QWidget):
    def __init__(self, args, calib):
        super().__init__()
        self.args, self.calib = args, calib
        self.assistant = self.overlay = self.engine = self.timer = None
        self._last_frame = 0.0
        self.setWindowTitle("Chess Screen Assistant")
        self.setMinimumWidth(440)

        # --- speed
        self.speed = QComboBox()
        for key, desc in humanizer.SPEED_LABELS:
            self.speed.addItem(f"{key} - {desc}", key)
        self.speed.setCurrentIndex(max(0, self.speed.findData(args.speed)))

        # --- dumbness
        self.dumb = QSlider(Qt.Orientation.Horizontal)
        self.dumb.setRange(0, 10)
        self.dumb.setValue(args.dumbness)
        self.dumb.setTickPosition(QSlider.TickPosition.TicksBelow)
        self.dumb.setTickInterval(1)
        self.dumb_val = QLabel()
        self.dumb. valueChanged.connect(self.update_dumb_label)

        # --- full power
        self.full = QCheckBox("Full power - all cores, deep search")
        self.full.toggled.connect(self.on_full)
        self.warn = QLabel("FULL POWER: near-100% accuracy, ban risk")
        self.warn.setStyleSheet("background:#be2d2d;color:white;font-weight:bold;padding:5px;border-radius:4px")
        self.warn.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.warn.setVisible(False)

        # --- other options
        self.color = QComboBox()
        for c in ("auto", "white", "black", "both"):
            self.color.addItem(c, c)
        self.hide = QCheckBox("Hide the move until it is time")
        self.debug = QCheckBox("Debug output")
        self.debug.setChecked(args.debug)

        # --- preview
        self.preview = QLabel("board preview")
        self.preview.setFixedSize(PREVIEW, PREVIEW)
        self.preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.preview.setStyleSheet("border:1px solid #555;color:#888")

        # --- buttons
        self.start_btn = QPushButton("Start")
        self.start_btn.clicked.connect(self.start)
        self.stop_btn = QPushButton("Stop")
        self.stop_btn.clicked.connect(self.stop)
        self.stop_btn.setEnabled(False)
        self.browse = QPushButton("Stockfish...")
        self.browse.clicked.connect(self.browse_engine)

        # --- status + log
        self.status = QLabel("Idle")
        self.status.setStyleSheet("font-weight:bold")
        self.logbox = QTextEdit()
        self.logbox.setReadOnly(True)
        self.logbox.setMinimumHeight(180)

        # --- layout
        top = QVBoxLayout()
        top.addWidget(QLabel("Speed"))
        top.addWidget(self.speed)
        top.addWidget(self.full)
        top.addWidget(self.warn)
        dumbrow = QHBoxLayout()
        dumbrow.addWidget(QLabel("Dumbness"))
        dumbrow.addWidget(self.dumb, 1)
        dumbrow.addWidget(self.dumb_val)
        top.addLayout(dumbrow)
        row = QHBoxLayout()
        row.addWidget(QLabel("Side"))
        row.addWidget(self.color, 1)
        top.addLayout(row)
        top.addWidget(self.hide)
        top.addWidget(self.debug)
        side = QVBoxLayout()
        side.addWidget(self.preview)
        side.addWidget(self.browse)
        mid = QHBoxLayout()
        mid.addLayout(top, 1)
        mid.addLayout(side)
        btns = QHBoxLayout()
        btns.addWidget(self.start_btn)
        btns.addWidget(self.stop_btn)

        box = QGroupBox("Settings")
        box.setLayout(mid)
        root = QVBoxLayout(self)
        root.addWidget(box)
        root.addLayout(btns)
        root.addWidget(self.status)
        root.addWidget(self.logbox, 1)

        self.update_dumb_label()
        self.on_full(self.speed.currentData() == "fullpower")

    def update_dumb_label(self):
        n = self.dumb.value()
        desc = dict(humanizer.DUMB_LABELS).get(n, "")
        self.dumb_val.setText(f"{n} - {desc}" if desc else str(n))

    def on_full(self, on):
        if on and self.speed.currentData() != "fullpower":
            self.speed.setCurrentIndex(self.speed.findData("fullpower"))
        if on:
            self.dumb.setValue(0)
        self.dumb.setEnabled(not on)
        self.warn.setVisible(on)

    def log(self, text):
        self.logbox.append(text)
        self.status.setText(text.strip()[:90])

    def frame(self, img):
        now = time.time()
        if now - self._last_frame < 0.2:
            return
        self._last_frame = now
        rgb = cv2.cvtColor(cv2.resize(img, (PREVIEW, PREVIEW)), cv2.COLOR_BGR2RGB)
        self.preview.setPixmap(QPixmap.fromImage(
            QImage(rgb.data, PREVIEW, PREVIEW, 3 * PREVIEW, QImage.Format.Format_RGB888).copy()))

    def browse_engine(self):
        path, _ = QFileDialog.getOpenFileName(self, "Locate Stockfish")
        if path:
            self.args.engine = path
            self.log(f"Engine: {path}")

    def start(self):
        exe = find_stockfish(self.args.engine)
        if exe is None:
            self.log("Stockfish not found. Install it, or use the Stockfish... button to point at the binary.")
            return
        a = argparse.Namespace(**vars(self.args))
        a.speed = self.speed.currentData()
        a.dumbness = 0 if a.speed == "fullpower" else self.dumb.value()
        a.fullpower = a.speed == "fullpower"
        a.color = self.color.currentData()
        a.hide_until_ready = self.hide.isChecked()
        a.debug = self.debug.isChecked()
        if a.fullpower:
            a.time = max(a.time, 5.0)

        try:
            self.engine = chess.engine.SimpleEngine.popen_uci(exe)
        except Exception as e:
            self.log(f"Could not start Stockfish: {e}")
            self.engine = None
            return
        try:
            if a.fullpower:
                self.engine.configure({"Threads": os.cpu_count() or 2, "Hash": 2048})
            else:
                self.engine.configure({"Threads": max(1, (os.cpu_count() or 2) // 2), "Hash": 256})
        except chess.engine.EngineError:
            pass

        self.overlay = Overlay(self.calib["region"] if self.calib else [0, 0, 200, 200],
                               self.calib["quad"] if self.calib else None, a.flip, a.hide_until_ready)
        self.overlay.set_warn(a.fullpower)
        self.overlay.show()
        self.assistant = Assistant(a, self.calib, self.overlay, self.engine, self.log, self.frame)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.assistant.tick)
        self.timer.start(a.interval)

        self.start_btn.setEnabled(False)
        self.stop_btn.setEnabled(True)
        for w in (self.speed, self.dumb, self.full, self.color, self.hide):
            w.setEnabled(False)
        self.log(f"Started: speed {a.speed}, dumbness {a.dumbness}. Start a new game so the starting")
        self.log("position is on screen. Wait for the frame to turn green before you move.")

    def stop(self):
        if self.timer is not None:
            self.timer.stop()
            self.timer = None
        if self.overlay is not None:
            self.overlay.close()
            self.overlay = None
        self.assistant = None
        if self.engine is not None:
            try:
                self.engine.quit()
            except Exception:
                pass
            self.engine = None
        self.start_btn.setEnabled(True)
        self.stop_btn.setEnabled(False)
        for w in (self.speed, self.dumb, self.color, self.hide):
            w.setEnabled(True)
        self.full.setEnabled(True)
        self.dumb.setEnabled(self.speed.currentData() != "fullpower")
        self.log("Stopped.")

    def closeEvent(self, _):
        self.stop()


# ---------------------------------------------------------------------------------- main
def find_stockfish(explicit):
    """First usable Stockfish path, or None."""
    cands = [explicit, shutil.which("stockfish"),
             "/opt/homebrew/bin/stockfish", "/usr/local/bin/stockfish",
             "/usr/bin/stockfish", "/usr/games/stockfish",
             r"C:\Program Files\Stockfish\stockfish.exe",
             r"C:\Program Files (x86)\Stockfish\stockfish.exe"]
    for cand in cands:
        if cand and os.path.exists(cand):
            return cand
    return None


def ask_menu(speed=None, dumbness=None):
    """Headless fallback: ask for speed and dumbness. Enter takes the default."""
    print()
    print("  How fast should it move?")
    for i, (key, desc) in enumerate(humanizer.SPEED_LABELS, 1):
        print(f"   {'*' if key == (speed or 'normal') else ' '} {i}) {key:<9} {desc}")
    while True:
        try:
            raw = input(f"  choose 1-{len(humanizer.SPEED_LABELS)} [Enter = normal]: ").strip()
        except EOFError:
            raw = ""
        if not raw:
            speed = speed or "normal"
            break
        if raw.isdigit() and 1 <= int(raw) <= len(humanizer.SPEED_LABELS):
            speed = humanizer.SPEED_LABELS[int(raw) - 1][0]
            break
        print("  Type one of the numbers above.")

    print()
    print("  How dumb should the moves look?  (it keeps winning either way)")
    for n, desc in humanizer.DUMB_LABELS:
        print(f"   {n:>2}) {desc}")
    while True:
        try:
            raw = input("  0-10 [Enter = 6]: ").strip()
        except EOFError:
            raw = ""
        if not raw:
            dumbness = 6 if dumbness is None else dumbness
            break
        if raw.isdigit() and 0 <= int(raw) <= 10:
            dumbness = int(raw)
            break
        print("  Type a number from 0 to 10.")

    print()
    print(f"  -> speed {speed}, dumbness {dumbness}.")
    return speed, dumbness


def load_calib(args):
    for path in (args.calibration, os.path.join(SCRIPT_DIR, "calibration.npz")):
        if os.path.exists(path):
            return load_calibration(path)
    return None


def run_headless(args):
    if args.profile:
        args.dumbness = humanizer.PROFILE_DUMB[args.profile]
    if args.instant:
        args.speed = "instant"
    if args.fullpower:
        args.speed = "fullpower"
    if args.menu or (not args.no_menu and args.speed is None and args.dumbness is None):
        args.speed, args.dumbness = ask_menu(args.speed, args.dumbness)
    if args.speed == "fullpower":
        args.fullpower = True
        if args.dumbness is None:
            args.dumbness = 0
    args.speed = args.speed or "normal"
    args.dumbness = 6 if args.dumbness is None else args.dumbness

    exe = find_stockfish(args.engine)
    if exe is None:
        sys.exit("Stockfish not found. Install it (brew install stockfish) or pass --engine /path/to/stockfish")
    calib = load_calib(args)

    engine = chess.engine.SimpleEngine.popen_uci(exe)
    try:
        if args.fullpower:
            engine.configure({"Threads": os.cpu_count() or 2, "Hash": 2048})
            args.time = max(args.time, 5.0)
        else:
            engine.configure({"Threads": max(1, (os.cpu_count() or 2) // 2), "Hash": 256})
    except chess.engine.EngineError:
        pass

    app = QApplication(sys.argv)
    overlay = Overlay(calib["region"] if calib else [0, 0, 200, 200], calib["quad"] if calib else None,
                      args.flip, args.hide_until_ready)
    overlay.set_warn(args.fullpower)
    overlay.show()
    assistant = Assistant(args, calib, overlay, engine)
    if not assistant.locate() and assistant.region is None:
        print("Looking for a chess board on screen...")

    timer = QTimer()
    timer.timeout.connect(assistant.tick)
    timer.start(args.interval)

    app.aboutToQuit.connect(engine.quit)
    signal.signal(signal.SIGINT, signal.SIG_DFL)
    print(f"Running: speed {args.speed}, dumbness {args.dumbness}.")
    if args.fullpower:
        print("\n  !! FULL POWER !! all cores, 2 GB hash, dumbness 0 - accuracy bans likeliest here.\n")
    print("Wait for the frame to turn green before you move. Ctrl+C to stop.")
    sys.exit(app.exec())


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--nogui", action="store_true", help="no control window, terminal menu instead")
    ap.add_argument("--color", choices=["auto", "white", "black", "both"], default="auto",
                    help="which side you play. auto = whoever is at the bottom of the board")
    ap.add_argument("--flip", action="store_true", help="force: board is displayed with black at the bottom")
    ap.add_argument("--no-flip", action="store_true", help="force: board is displayed with white at the bottom")
    ap.add_argument("--engine", help="path to the stockfish binary")
    ap.add_argument("--castling", default="auto",
                    help="castling rights when you start mid-game. auto, '-', or letters like Kq")
    ap.add_argument("--time", type=float, default=0.5, help="seconds Stockfish thinks per move")
    ap.add_argument("--speed", choices=list(humanizer.SPEEDS),
                    help="instant / fast / normal / slow / fullpower")
    ap.add_argument("--dumbness", type=int, choices=range(11), metavar="0-10",
                    help="how sloppy the moves look. 0 = engine, 10 = beginner")
    ap.add_argument("--fullpower", action="store_true",
                    help="all cores, big hash, deep search, dumbness 0. Most detectable")
    ap.add_argument("--profile", choices=list(humanizer.PROFILE_DUMB),
                    help="shortcut: max=0, stealth=3, human=5, club=7")
    ap.add_argument("--instant", action="store_true", help="same as --speed instant")
    ap.add_argument("--menu", action="store_true", help="show the terminal menu in --nogui mode")
    ap.add_argument("--no-menu", action="store_true", help="never show the terminal menu")
    ap.add_argument("--hide-until-ready", action="store_true",
                    help="only show the destination square once it is time to move")
    ap.add_argument("--interval", type=int, default=200, help="milliseconds between screen checks")
    ap.add_argument("--calibration", default="calibration.npz", help="optional, from calibrate.py")
    ap.add_argument("--debug", action="store_true", help="explain why the board can't be read")
    args = ap.parse_args()

    if args.nogui:
        run_headless(args)
        return

    if args.profile:
        args.dumbness = humanizer.PROFILE_DUMB[args.profile]
    if args.instant:
        args.speed = "instant"
    args.speed = args.speed or "normal"
    args.dumbness = 6 if args.dumbness is None else args.dumbness

    app = QApplication(sys.argv)
    panel = ControlPanel(args, load_calib(args))
    panel.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()