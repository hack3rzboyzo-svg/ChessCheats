"""
main.py - watches your chess board, asks Stockfish for the best move, and highlights it.

Usage:
  python main.py                # works for white AND black: it detects which side is at the
                                # bottom of the board and suggests moves for that side
  python main.py --color both   # show the best move for whoever is to move
  (--color white|black, --flip, --no-flip exist only to override the auto-detection)

The overlay draws a BLUE frame on the square to move FROM and a GREEN frame on the
square to move TO, plus a small label above the board (move + evaluation).
Frames are drawn on the square edges only, so they never get mistaken for pieces.
"""
import argparse
import os
import shutil
import signal
import sys
import time

import chess
import chess.engine
import cv2
import numpy as np
from PySide6.QtCore import QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import QApplication, QWidget

from chessvision import (DIFF_THRESH, SQ, START_OCC, START_POSITION, START_UNION, read_tones, board_colors, classify_square,
                         display_to_square, find_board_generic, grab_region, grid_homography,
                         learn_params, learn_theme, load_calibration, load_themes, looks_flipped,
                         open_screen, read_highlights, read_occupancy, read_position, save_theme,
                         split_squares, theme_from_calibration)

MARGIN_TOP = 36        # px above the board reserved for the text label
SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
THEME_DIR = os.path.join(SCRIPT_DIR, "themes")   # board/piece styles the script has learned
RESYNC_TICKS = 6       # still frames before giving up on move-tracking and re-reading from scratch


# ----------------------------------------------------------------------------- overlay
class Overlay(QWidget):
    def __init__(self, region, quad, flip):
        super().__init__()
        W = Qt.WindowType
        self.setWindowFlags(W.FramelessWindowHint | W.WindowStaysOnTopHint | W.Tool
                            | W.WindowTransparentForInput)       # clicks pass straight through
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WidgetAttribute.WA_MacAlwaysShowToolWindow)
        self.flip = flip
        self.frm = self.to = None
        self.text = ""
        self.set_region(region, quad)

    def set_region(self, region, quad):
        """(Re)position the overlay over the board - called again if the board is found elsewhere."""
        left, top, w, h = region
        self.setGeometry(left, top - MARGIN_TOP, w, h + MARGIN_TOP)
        if quad is None:
            quad = np.float32([[0, 0], [w, 0], [w, h], [0, h]])
        q = np.float32(quad) + np.float32([0, MARGIN_TOP])   # corners in this widget's coordinates
        self.H = grid_homography(q)                          # board grid units -> widget points
        self.cell = float(cv2.contourArea(q.reshape(-1, 1, 2))) ** 0.5 / 8
        self.update()

    def set_flip(self, flip):
        self.flip = flip
        self.update()

    def set_state(self, text, frm=None, to=None):
        self.text, self.frm, self.to = text, frm, to
        self.update()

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
        for sq, colour in ((self.frm, QColor(0, 170, 255)), (self.to, QColor(0, 230, 100))):
            if sq is None:
                continue
            pen = QPen(colour)
            pen.setWidthF(t)
            pen.setJoinStyle(Qt.PenJoinStyle.MiterJoin)
            p.setPen(pen)
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawPolygon(self._square_poly(sq, inset))
        if self.text:
            font = QFont()
            font.setPointSize(15)
            font.setBold(True)
            p.setFont(font)
            width = p.fontMetrics().horizontalAdvance(self.text) + 24
            pill = QRectF(0, 2, width, 30)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(20, 20, 20, 210))
            p.drawRoundedRect(pill, 8, 8)
            p.setPen(QColor(255, 255, 255))
            p.drawText(pill, Qt.AlignmentFlag.AlignCenter, self.text)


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
    def __init__(self, args, calib, overlay, engine):
        self.args, self.overlay, self.engine = args, overlay, engine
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
        small = cv2.resize(cv2.cvtColor(img, cv2.COLOR_BGR2GRAY), (64, 64), interpolation=cv2.INTER_AREA)
        if self.prev_small is not None and np.count_nonzero(cv2.absdiff(small, self.prev_small) > 12) < 5:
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
        self.last_status = None
        side = {chess.WHITE: "White", chess.BLACK: "Black", None: "both sides"}[self.me]
        print(f"Tracking this game from the starting position - suggestions for {side}.")
        if img is not None and len(self.themes) < 6 and not self.known_style(img):   # keep shapes for joining mid-game later
            try:
                theme, _ = learn_theme(img)
                if theme is not None:
                    print(f"Also saved this board style ({save_theme(theme, THEME_DIR)}).")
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
                print("  (move taken back)")
                self.suggest()
                return
        moves = self.find_moves(union, tones, p["cut"])
        if moves:
            sans = []
            for mv in moves:
                sans.append(self.game.san(mv))
                self.game.push(mv)
                self.hist.append(self.game.occupied)
            print("  moves:", " ".join(sans))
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
            print("  last-move highlight:", ", ".join(sorted(chess.square_name(s) for s in hl)) or "none")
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
            print(text)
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
            print(f"Board found at {region}.")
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
        print("Can't read squares:", ", ".join(bad))
        if len(bad) >= 8:
            print("  -> That many bad squares usually means something other than your board is in the")
            print("     capture box (another tab, a window on top, or the board moved). Make sure the")
            print("     chess board is visible, uncovered, and in the same place as when you calibrated.")
        if not self.said_where:
            self.said_where = True
            print(f"  Saved debug_board.png (flattened board, red = unreadable) and "
                  f"debug_capture.png (raw capture of your region) in: {os.getcwd()}")
            print(f"  Capture box (points): {self.region}   raw image size (px): {raw.shape[1]}x{raw.shape[0]}")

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
            print("Board orientation:", "BLACK at the bottom" if self.flip else "WHITE at the bottom")
        self.base = pieces
        cands = last_move_candidates(pieces, hl)
        ht = turn_from_candidates(pieces, cands)
        if pieces == START_POSITION:
            self.turn = chess.WHITE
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
        print(board.fen())
        if not board.is_valid():
            self.overlay.set_state("Can't read board")
            print("  -> That isn't a legal chess position, so the board was misread. I'll look for the board")
            print("     again; if you changed the board/piece style, start a new game and I'll learn it.")
        elif board.is_game_over():
            self.overlay.set_state("Game over")
        elif self.me is not None and board.turn != self.me:
            self.overlay.set_state("Opponent's move...")
        else:
            info = self.engine.analyse(board, chess.engine.Limit(time=self.args.time))
            move = info["pv"][0]
            sc = info["score"].pov(board.turn)
            if sc.is_mate():
                m = sc.mate()
                ev = f"mate in {m}" if m > 0 else f"mated in {-m}"
            else:
                ev = f"{sc.score() / 100:+.2f}"
            text = f"{board.san(move)}   {ev}"
            print("  best:", text)
            self.overlay.set_state(text, move.from_square, move.to_square)


# ---------------------------------------------------------------------------------- main
def find_stockfish(explicit):
    for cand in (explicit, shutil.which("stockfish"),
                 "/opt/homebrew/bin/stockfish", "/usr/local/bin/stockfish"):
        if cand and os.path.exists(cand):
            return cand
    sys.exit("Stockfish not found. Install it (brew install stockfish) or pass --engine /path/to/stockfish")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--color", choices=["auto", "white", "black", "both"], default="auto",
                    help="which side you play. auto = whoever is at the bottom of the board "
                         "(default); both = suggest for whoever is to move")
    ap.add_argument("--flip", action="store_true", help="force: board is displayed with black at the bottom")
    ap.add_argument("--no-flip", action="store_true", help="force: board is displayed with white at the bottom")
    ap.add_argument("--engine", help="path to the stockfish binary")
    ap.add_argument("--castling", default="auto",
                    help="castling rights when you start mid-game. auto = assume allowed if king and rook "
                         "are on their home squares (can be wrong); '-' = none; or letters like Kq")
    ap.add_argument("--time", type=float, default=0.25, help="seconds Stockfish thinks per move")
    ap.add_argument("--interval", type=int, default=200, help="milliseconds between screen checks")
    ap.add_argument("--calibration", default="calibration.npz", help="optional, from calibrate.py")
    ap.add_argument("--debug", action="store_true", help="explain why the board can't be read")
    args = ap.parse_args()

    calib = None                                    # optional: only used if you ran calibrate.py
    for path in (args.calibration, os.path.join(SCRIPT_DIR, "calibration.npz")):
        if os.path.exists(path):
            calib = load_calibration(path)
            break

    engine = chess.engine.SimpleEngine.popen_uci(find_stockfish(args.engine))
    try:
        engine.configure({"Threads": max(1, (os.cpu_count() or 2) // 2), "Hash": 256})
    except chess.engine.EngineError:
        pass

    app = QApplication(sys.argv)
    overlay = Overlay(calib["region"] if calib else [0, 0, 200, 200], calib["quad"] if calib else None, args.flip)
    overlay.show()
    assistant = Assistant(args, calib, overlay, engine)
    if not assistant.locate() and assistant.region is None:
        print("Looking for a chess board on screen...")

    timer = QTimer()
    timer.timeout.connect(assistant.tick)
    timer.start(args.interval)

    app.aboutToQuit.connect(engine.quit)
    signal.signal(signal.SIGINT, signal.SIG_DFL)      # Ctrl+C in the terminal quits
    print("Running. Start a new game (or have the starting position on screen) so I can follow it.")
    print("Press Ctrl+C in this terminal to stop.")
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
