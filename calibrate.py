"""
calibrate.py - run this ONCE (and again if you move/resize the board or change theme).

  1. Put your chess board on screen at the STARTING position (either side at the bottom,
     the orientation is detected automatically).
  2. Run:  python calibrate.py
  3. You get 5 seconds to switch to the board, then the screen freezes.
  4. Drag a box roughly around the board. Four corner handles appear plus a green 8x8
     grid preview. Drag each corner (or use the arrow keys) until the grid lines sit
     exactly on the squares. The corners can form any quadrilateral, so a skewed or
     rotated board works too.
  5. Press ENTER / SPACE, double-click, or click the Confirm button.

Keys:  arrows = nudge selected corner (SHIFT = 5x)   R = start over   ESC = cancel
"""
import argparse
import sys
import time

import chess
import cv2
import numpy as np
from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QImage, QPainter, QPen, QPixmap
from PySide6.QtWidgets import QApplication, QWidget

from chessvision import (board_from_shot, MIN_AREA, PIECE_TYPES, SQ, classify_square, corner_bg, display_to_square,
                         grab_region, grid_homography, load_calibration, looks_flipped, open_screen,
                         piece_brightness, read_position, silhouette, split_squares, start_piece,
                         white_is_on_top)

HELP = ("Drag a box around the board, then drag the 4 corner handles until the green grid "
        "matches the squares.  Arrows nudge (SHIFT = 5x) | R = reset | ESC = cancel | "
        "ENTER / double-click / Confirm = save")


class RegionPicker(QWidget):
    """Frozen full-screen screenshot with 4 draggable corners (TL, TR, BR, BL)."""
    HANDLE_R = 14

    def __init__(self, screenshot_bgr):
        super().__init__()
        h, w, _ = screenshot_bgr.shape
        rgb = cv2.cvtColor(screenshot_bgr, cv2.COLOR_BGR2RGB)
        self.pix = QPixmap.fromImage(QImage(rgb.data, w, h, 3 * w, QImage.Format.Format_RGB888).copy())
        self.setWindowFlags(Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setMouseTracking(True)
        self.setCursor(Qt.CursorShape.CrossCursor)
        self.quad = None            # list of 4 QPointF once a box has been drawn
        self.drag_idx = None
        self.sel = 0
        self.rect_start = self.rect_end = None
        self.cursor_pos = QPointF()
        self.msg = ""
        self.chosen = None          # final corners as [(x, y), ...] in screen points

    # ---- geometry helpers --------------------------------------------------------
    def _confirm_rect(self):
        return QRectF(self.width() / 2 - 80, self.height() - 70, 160, 44)

    def _nearest_handle(self, pos):
        if not self.quad:
            return None
        d = [((q.x() - pos.x()) ** 2 + (q.y() - pos.y()) ** 2) ** 0.5 for q in self.quad]
        i = int(np.argmin(d))
        return i if d[i] <= self.HANDLE_R * 1.8 else None

    def _square_from_drag(self):
        a, b = self.rect_start, self.rect_end
        dx, dy = b.x() - a.x(), b.y() - a.y()
        side = min(abs(dx), abs(dy))
        x0 = a.x() if dx >= 0 else a.x() - side
        y0 = a.y() if dy >= 0 else a.y() - side
        return x0, y0, side

    # ---- painting ----------------------------------------------------------------
    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.drawPixmap(self.rect(), self.pix)

        if self.rect_start and self.rect_end:
            x0, y0, side = self._square_from_drag()
            p.setPen(QPen(QColor(255, 60, 60), 2))
            p.drawRect(QRectF(x0, y0, side, side))

        if self.quad:
            pts = np.float32([[q.x(), q.y()] for q in self.quad])
            try:
                H = grid_homography(pts)
                p.setPen(QPen(QColor(0, 230, 100, 200), 1))
                for i in range(9):
                    for line in ([[i, 0], [i, 8]], [[0, i], [8, i]]):
                        a, b = cv2.perspectiveTransform(np.float32([line]), H)[0]
                        p.drawLine(QPointF(*a), QPointF(*b))
            except cv2.error:
                pass
            p.setPen(QPen(QColor(255, 60, 60), 2))
            for i in range(4):
                p.drawLine(self.quad[i], self.quad[(i + 1) % 4])
            for i, q in enumerate(self.quad):
                p.setBrush(QColor(255, 220, 0) if i == self.sel else QColor(255, 60, 60))
                p.setPen(QPen(QColor(255, 255, 255), 2))
                p.drawEllipse(q, 6, 6)
            # confirm button
            r = self._confirm_rect()
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(0, 160, 80))
            p.drawRoundedRect(r, 10, 10)
            p.setPen(QColor(255, 255, 255))
            f = QFont(); f.setPointSize(16); f.setBold(True); p.setFont(f)
            p.drawText(r, Qt.AlignmentFlag.AlignCenter, "Confirm")

        # zoom loupe while dragging
        if self.drag_idx is not None or self.rect_start is not None:
            c = self.cursor_pos
            sx = self.pix.width() / self.width()
            src = QRectF((c.x() - 20) * sx, (c.y() - 20) * sx, 40 * sx, 40 * sx)
            lx = c.x() + 30 if c.x() + 200 < self.width() else c.x() - 190
            ly = c.y() + 30 if c.y() + 200 < self.height() else c.y() - 190
            dst = QRectF(lx, ly, 160, 160)
            p.drawPixmap(dst, self.pix, src)
            p.setPen(QPen(QColor(255, 255, 255), 2)); p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRect(dst)
            p.setPen(QPen(QColor(255, 0, 0), 1))
            p.drawLine(QPointF(dst.center().x(), dst.top()), QPointF(dst.center().x(), dst.bottom()))
            p.drawLine(QPointF(dst.left(), dst.center().y()), QPointF(dst.right(), dst.center().y()))

        # instructions
        f = QFont(); f.setPointSize(13); p.setFont(f)
        text = self.msg or HELP
        w = min(self.width() - 20, p.fontMetrics().horizontalAdvance(text) + 24)
        pill = QRectF(10, 10, w, 30)
        p.setPen(Qt.PenStyle.NoPen); p.setBrush(QColor(20, 20, 20, 220))
        p.drawRoundedRect(pill, 8, 8)
        p.setPen(QColor(255, 255, 255))
        p.drawText(pill, Qt.AlignmentFlag.AlignCenter, text)

    # ---- mouse -------------------------------------------------------------------
    def mousePressEvent(self, e):
        pos = e.position()
        self.cursor_pos = pos
        self.msg = ""
        if self.quad and self._confirm_rect().contains(pos):
            self._accept()
            return
        idx = self._nearest_handle(pos)
        if idx is not None:
            self.drag_idx = self.sel = idx
        else:
            self.quad = None
            self.rect_start = self.rect_end = pos
        self.update()

    def mouseMoveEvent(self, e):
        pos = e.position()
        self.cursor_pos = pos
        if self.drag_idx is not None:
            self.quad[self.drag_idx] = pos
        elif self.rect_start is not None:
            self.rect_end = pos
        self.update()

    def mouseReleaseEvent(self, e):
        if self.rect_start is not None:
            x0, y0, side = self._square_from_drag()
            self.rect_start = self.rect_end = None
            if side > 40:
                self.quad = [QPointF(x0, y0), QPointF(x0 + side, y0),
                             QPointF(x0 + side, y0 + side), QPointF(x0, y0 + side)]
        self.drag_idx = None
        self.update()

    def mouseDoubleClickEvent(self, e):
        if self.quad:
            self._accept()

    # ---- keyboard ----------------------------------------------------------------
    def keyPressEvent(self, e):
        k = e.key()
        K = Qt.Key
        if k in (K.Key_Return, K.Key_Enter, K.Key_Space):
            self._accept()
        elif k == K.Key_Escape:
            self.close()
        elif k == K.Key_R:
            self.quad = None
            self.update()
        elif self.quad and k in (K.Key_Left, K.Key_Right, K.Key_Up, K.Key_Down):
            step = 5 if e.modifiers() & Qt.KeyboardModifier.ShiftModifier else 1
            dx = {K.Key_Left: -step, K.Key_Right: step}.get(k, 0)
            dy = {K.Key_Up: -step, K.Key_Down: step}.get(k, 0)
            self.quad[self.sel] = self.quad[self.sel] + QPointF(dx, dy)
            self.update()
        elif self.quad and k in (K.Key_1, K.Key_2, K.Key_3, K.Key_4):
            self.sel = k - K.Key_1          # keys 1-4 pick which corner the arrows move
            self.update()

    def _accept(self):
        if not self.quad:
            self.msg = "Drag a box around the board first."
            self.update()
            return
        pts = np.float32([[q.x(), q.y()] for q in self.quad]).reshape(-1, 1, 2)
        if not cv2.isContourConvex(pts) or cv2.contourArea(pts, True) < 80 * 80:
            self.msg = "Corners must go top-left, top-right, bottom-right, bottom-left (no twists)."
            self.update()
            return
        self.chosen = [(q.x(), q.y()) for q in self.quad]
        self.close()


def realign(board, old):
    """--region-only: keep the learned piece templates, just re-measure square colours on the
    current board and check that it reads as a legal chess position."""
    empty_bg = {True: [], False: []}
    found = unreadable = 0
    for row, col, sq in split_squares(board):
        got = classify_square(sq, old["templates"], old["thresh"])
        if got == "?":
            unreadable += 1
        elif got is None:
            empty_bg[(row + col) % 2 == 0].append(corner_bg(sq))
        else:
            found += 1
    light = np.median(np.array(empty_bg[True]), axis=0) if empty_bg[True] else None
    dark = np.median(np.array(empty_bg[False]), axis=0) if empty_bg[False] else None

    legal = False
    pieces = read_position(board, old["templates"], old["thresh"], False)
    if pieces is not None:
        if looks_flipped(pieces):
            pieces = pieces[::-1]
        b = chess.Board(None)
        for s, p in enumerate(pieces):
            if p:
                b.set_piece_at(s, chess.Piece.from_symbol(p))
        for turn in (True, False):
            b.turn = turn
            legal = legal or b.is_valid()
    return light, dark, found, unreadable, legal


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--flip", action="store_true", help="force: board is shown with BLACK at the bottom")
    ap.add_argument("--no-flip", action="store_true", help="force: board is shown with WHITE at the bottom")
    ap.add_argument("--out", default="calibration.npz")
    ap.add_argument("--region-only", action="store_true",
                    help="board moved/resized? keep the learned pieces and only re-pick the board corners "
                         "(works mid-game, no need for the starting position)")
    args = ap.parse_args()

    app = QApplication([])
    if args.region_only:
        print("Make sure the whole board is visible and uncovered (any position is fine).")
    else:
        print("Set your board to the STARTING position now.")
    for i in range(5, 0, -1):
        print(f"  screenshot in {i}...", end="\r", flush=True)
        time.sleep(1)
    print()

    with open_screen() as sct:
        mon = sct.monitors[1]                      # main display
        shot = np.array(sct.grab(mon))[:, :, :3].copy()

    picker = RegionPicker(shot)
    picker.showFullScreen()
    picker.activateWindow()
    picker.raise_()
    picker.setFocus()
    app.exec()
    if picker.chosen is None:
        sys.exit("No region chosen - run again (drag a box, then press ENTER or click Confirm).")

    # The picker window can differ slightly from the real screen size (e.g. the notch on
    # newer MacBooks), so scale its coordinates to the screenshot's coordinate space.
    sx = mon["width"] / picker.width()
    sy = mon["height"] / picker.height()
    print(f"Picker window {picker.width()}x{picker.height()} vs screen {mon['width']}x{mon['height']} points")
    pts = np.float32(picker.chosen) * np.float32([sx, sy])
    left = max(0, int(np.floor(pts[:, 0].min())) - 1)
    top = max(0, int(np.floor(pts[:, 1].min())) - 1)
    right = int(np.ceil(pts[:, 0].max())) + 1
    bottom = int(np.ceil(pts[:, 1].max())) + 1
    region = [mon["left"] + left, mon["top"] + top, right - left, bottom - top]
    quad = pts - np.float32([left, top])           # corners relative to the capture box
    print("Capture box (screen points):", region)

    # Use the screenshot taken BEFORE the picker opened. (Re-capturing the screen here caught the
    # picker window while it was still fading out - its handles and grid ended up in the picture.)
    board = board_from_shot(shot, pts, mon["width"])

    if args.region_only:
        try:
            old = load_calibration(args.out)
        except OSError:
            sys.exit(f"No {args.out} yet - run the full  python3 calibrate.py  once first.")
        light, dark, found, unreadable, legal = realign(board, old)
        cv2.imwrite("calibration_preview.png", board)
        print(f"Read {found} pieces, {unreadable} unreadable squares.")
        if legal and unreadable == 0:
            print("Board reads as a legal chess position - alignment looks good.")
        else:
            print("WARNING: that does not read as a legal position. Make sure the 4 corners sit exactly on the")
            print("board's outer corners (use the zoom loupe), and no arrows/dots/windows cover the board.")
        extra = {}
        if light is not None and dark is not None:
            extra = {"light_bg": light, "dark_bg": dark}
        th = old["thresh"] if isinstance(old["thresh"], dict) else {t: old["thresh"] for t in PIECE_TYPES}
        np.savez(args.out, region=np.array(region), quad=quad,
                 thresh=float(np.mean(list(th.values()))),
                 thresh_by_type=np.array([th[t] for t in PIECE_TYPES]),
                 **extra, **old["templates"])
        print(f"Saved {args.out}")
        return

    # --- which way up is the board? (auto-detected unless you forced it) ---------
    flip = args.flip or (not args.no_flip and white_is_on_top(board))
    print("Board orientation:", "BLACK at the bottom" if flip else "WHITE at the bottom")

    # --- learn one template per piece type from the starting position -------------
    sums = {t: np.zeros((SQ, SQ), np.float32) for t in PIECE_TYPES}
    counts = dict.fromkeys(PIECE_TYPES, 0)
    bright = {t: {True: [], False: []} for t in PIECE_TYPES}
    empty_bg = {True: [], False: []}      # True = light square
    bad = []
    for row, col, sq in split_squares(board):
        want = start_piece(row, col, flip)
        sil = silhouette(sq)
        name = chess.square_name(display_to_square(row, col, flip))
        if want is None:
            if sil.sum() >= MIN_AREA:
                bad.append(f"{name} (should be empty)")
            else:
                empty_bg[(row + col) % 2 == 0].append(corner_bg(sq))
        elif sil.sum() < MIN_AREA:
            bad.append(f"{name} (piece not found)")
        else:
            sums[want.lower()] += sil
            counts[want.lower()] += 1
            bright[want.lower()][want.isupper()].append(piece_brightness(sq, sil))
    if bad:
        print("WARNING - problem squares:", ", ".join(bad))
        print("Is the board at the starting position, with the corners placed on the board edges,")
        print("and no arrows/highlights on it?")
    if min(counts.values()) == 0:
        sys.exit("Could not find every piece type - calibration failed. Check calibration_preview.png")

    templates = {t: sums[t] / counts[t] for t in PIECE_TYPES}
    # separate white/black brightness cut-off for every piece type (queens/kings are darker inside)
    thresh = {t: (np.mean(bright[t][True]) + np.mean(bright[t][False])) / 2 for t in PIECE_TYPES}
    light_bg = np.median(np.array(empty_bg[True]), axis=0) if empty_bg[True] else None
    dark_bg = np.median(np.array(empty_bg[False]), axis=0) if empty_bg[False] else None

    # --- self-test + preview image -----------------------------------------------
    wrong = []
    preview = board.copy()
    for row, col, sq in split_squares(board):
        want = start_piece(row, col, flip)
        got = classify_square(sq, templates, thresh)
        if got != want:
            wrong.append(chess.square_name(display_to_square(row, col, flip)))
        if got:
            cv2.putText(preview, got, (col * SQ + 4, row * SQ + 18),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 0, 255), 2)
    for i in range(9):
        cv2.line(preview, (i * SQ, 0), (i * SQ, 512), (0, 200, 0), 1)
        cv2.line(preview, (0, i * SQ), (512, i * SQ), (0, 200, 0), 1)
    cv2.imwrite("calibration_preview.png", preview)
    print(f"Self-test: {64 - len(wrong)}/64 squares read correctly", "" if not wrong else f"(wrong: {wrong})")

    extra = {}
    if light_bg is not None and dark_bg is not None:
        extra = {"light_bg": light_bg, "dark_bg": dark_bg}
    np.savez(args.out, region=np.array(region), quad=quad,
             thresh=float(np.mean(list(thresh.values()))),
             thresh_by_type=np.array([thresh[t] for t in PIECE_TYPES]),
             **extra, **templates)
    print(f"Saved {args.out} and calibration_preview.png")


if __name__ == "__main__":
    main()
