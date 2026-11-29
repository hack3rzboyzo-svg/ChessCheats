"""
chessvision.py - shared helpers that turn a screenshot of a chess board into a position.

How recognition works (the idea in 4 steps):
  1. The board region is resized to 512x512, so every square is exactly 64x64 pixels.
  2. For each square we estimate the *background* colour from its four corners
     (a piece never reaches the corners), then mark every pixel that differs from
     that background. This gives a piece "silhouette" that ignores whether the
     square is light, dark, or highlighted as a last move.
  3. The silhouette is compared against 6 template silhouettes (pawn, knight,
     bishop, rook, queen, king) that calibrate.py learned from YOUR piece set.
  4. White vs black is decided by how bright the inside of the piece is.
"""
import zlib

import chess
import cv2
import mss
import numpy as np

BOARD_PX = 512            # board is resized to this before analysis
SQ = BOARD_PX // 8        # 64 px per square
PAD = 8                   # allowed shift (px) when matching templates
EDGE = 6                  # ignore this many px at square edges (overlay frames, labels)
DIFF_THRESH = 40          # how different from the background a pixel must be to count
MIN_AREA = int(0.04 * SQ * SQ)   # smaller blobs than this = empty square
MATCH_MIN = 0.45          # minimum template-match score to accept a piece
PIECE_TYPES = "pnbrqk"

# Starting position as displayed with WHITE at the bottom (row 0 = rank 8).
START_LAYOUT = [
    "rnbqkbnr",
    "pppppppp",
    "........",
    "........",
    "........",
    "........",
    "PPPPPPPP",
    "RNBQKBNR",
]


def display_to_square(row, col, flip):
    """Screen grid position (row 0 = top) -> python-chess square index."""
    if flip:  # black at the bottom
        return chess.square(7 - col, row)
    return chess.square(col, 7 - row)


def start_piece(row, col, flip):
    """Which piece should be at this screen position in the starting position."""
    ch = START_LAYOUT[7 - row][7 - col] if flip else START_LAYOUT[row][col]
    return None if ch == "." else ch


# The start position as a tuple indexed by chess square (None = empty).
START_POSITION = tuple(
    None if START_LAYOUT[7 - chess.square_rank(s)][chess.square_file(s)] == "."
    else START_LAYOUT[7 - chess.square_rank(s)][chess.square_file(s)]
    for s in range(64)
)


def open_screen():
    """Open a screen-capture session (uses mss.MSS on new versions, mss.mss on old ones)."""
    return mss.MSS() if hasattr(mss, "MSS") else mss.mss()


def grid_homography(quad):
    """3x3 matrix mapping board-grid units (0..8, col to the right, row down) onto
    the four corners [TL, TR, BR, BL] given in `quad`."""
    grid = np.float32([[0, 0], [8, 0], [8, 8], [0, 8]])
    return cv2.getPerspectiveTransform(grid, np.float32(quad))


def grab_region(sct, region, quad=None):
    """Capture the board as a flat 512x512 BGR image.

    region = [left, top, width, height] in screen points (a box that contains the board)
    quad   = 4 corners [TL, TR, BR, BL] of the board, in points, relative to that box.
             If given, the board is perspective-corrected so a skewed/rotated board
             still comes out as a perfect square grid.
    """
    left, top, w, h = (int(v) for v in region)
    shot = sct.grab({"left": left, "top": top, "width": w, "height": h})
    img = np.array(shot)[:, :, :3]            # BGRA -> BGR
    if quad is None:
        return cv2.resize(img, (BOARD_PX, BOARD_PX), interpolation=cv2.INTER_AREA)
    sx, sy = img.shape[1] / w, img.shape[0] / h   # Retina: pixels per point
    src = np.float32(quad) * np.float32([sx, sy])
    dst = np.float32([[0, 0], [BOARD_PX, 0], [BOARD_PX, BOARD_PX], [0, BOARD_PX]])
    M = cv2.getPerspectiveTransform(src, dst)
    return cv2.warpPerspective(img, M, (BOARD_PX, BOARD_PX), flags=cv2.INTER_LINEAR)


def board_from_shot(shot, corners_pts, monitor_width):
    """Flatten the board out of an ALREADY TAKEN full-screen screenshot.
    corners_pts = [TL, TR, BR, BL] in screen points. Used by calibrate.py so the picture is never
    taken while the picker window is still fading out."""
    scale = shot.shape[1] / monitor_width
    src = np.float32(corners_pts) * scale
    dst = np.float32([[0, 0], [BOARD_PX, 0], [BOARD_PX, BOARD_PX], [0, BOARD_PX]])
    return cv2.warpPerspective(shot, cv2.getPerspectiveTransform(src, dst), (BOARD_PX, BOARD_PX),
                               flags=cv2.INTER_LINEAR)


def split_squares(board_img):
    """Yield (row, col, 64x64 image) for all 64 squares, row 0 = top of screen."""
    for row in range(8):
        for col in range(8):
            yield row, col, board_img[row * SQ:(row + 1) * SQ, col * SQ:(col + 1) * SQ]


def corner_bg(sq):
    """Background colour of a square, estimated from its four corners (pieces never reach them)."""
    k = 8
    corners = [sq[k:2 * k, k:2 * k], sq[k:2 * k, -2 * k:-k],
               sq[-2 * k:-k, k:2 * k], sq[-2 * k:-k, -2 * k:-k]]
    return np.median(np.concatenate([c.reshape(-1, 3) for c in corners]), axis=0)


def silhouette(sq, thr=DIFF_THRESH):
    """Binary (0/1) 64x64 mask of the piece on this square (all zeros if empty).
    `thr` = how different from the square's background a pixel must be (varies per theme)."""
    bg = corner_bg(sq)

    diff = np.abs(sq.astype(np.int16) - bg.astype(np.int16)).max(axis=2)
    mask = (diff > thr).astype(np.uint8)
    mask[:EDGE, :] = 0
    mask[-EDGE:, :] = 0
    mask[:, :EDGE] = 0
    mask[:, -EDGE:] = 0
    mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, np.ones((3, 3), np.uint8))

    # keep only the biggest blob (drops coordinate letters/numbers in corners)
    n, labels, stats, _ = cv2.connectedComponentsWithStats(mask)
    if n <= 1:
        return np.zeros((SQ, SQ), np.uint8)
    keep = 1 + int(np.argmax(stats[1:, cv2.CC_STAT_AREA]))
    mask = (labels == keep).astype(np.uint8)

    # fill holes so white pieces (outline only) become solid shapes
    contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    filled = np.zeros_like(mask)
    cv2.drawContours(filled, contours, -1, 1, thickness=cv2.FILLED)
    return filled


def piece_brightness(sq, sil):
    """Average grey level inside the piece body (bright = white piece)."""
    gray = cv2.cvtColor(sq, cv2.COLOR_BGR2GRAY)
    inner = cv2.erode(sil, np.ones((9, 9), np.uint8))   # skip the outline
    if inner.sum() < 30:
        inner = sil
    return float(gray[inner > 0].mean())


def white_is_on_top(board_img, thr=DIFF_THRESH):
    """Looking at a STARTING position: are the white pieces at the top (board flipped)?"""
    def avg(rows):
        vals = []
        for row, col, sq in split_squares(board_img):
            if row in rows:
                sil = silhouette(sq, thr)
                if sil.sum() >= MIN_AREA:
                    vals.append(piece_brightness(sq, sil))
        return float(np.mean(vals)) if vals else 0.0
    return avg({0, 1}) > avg({6, 7})


def looks_flipped(pieces):
    """Given a position read with some orientation guess, do the white pieces sit on the
    black side of the board (so the guess is upside down)? False if unclear."""
    w = [chess.square_rank(sq) for sq, p in enumerate(pieces) if p and p.isupper()]
    b = [chess.square_rank(sq) for sq, p in enumerate(pieces) if p and p.islower()]
    if not w or not b:
        return False
    return float(np.mean(w)) > float(np.mean(b)) + 0.5


def classify_square(sq, templates, thresh, thr=DIFF_THRESH):
    """Return None (empty), a piece symbol like 'N' / 'p', or '?' (can't tell)."""
    sil = silhouette(sq, thr)
    if sil.sum() < MIN_AREA:
        return None
    x, y, w, h = cv2.boundingRect(sil)
    if h < 0.40 * SQ or w < 0.30 * SQ:      # too small to be a piece: legal-move dot, label...
        return None
    padded = cv2.copyMakeBorder(sil.astype(np.float32), PAD, PAD, PAD, PAD,
                                cv2.BORDER_CONSTANT, value=0)
    best_t, best_s = None, -1.0
    for t, tmpl in templates.items():
        res = np.nan_to_num(cv2.matchTemplate(padded, tmpl, cv2.TM_CCOEFF_NORMED))
        s = float(res.max())
        if s > best_s:
            best_t, best_s = t, s
    if best_s < MATCH_MIN:
        return "?"
    limit = thresh[best_t] if isinstance(thresh, dict) else thresh   # per-piece-type cut-off
    is_white = piece_brightness(sq, sil) > limit
    return best_t.upper() if is_white else best_t


def read_position(board_img, templates, thresh, flip, cache=None, thr=DIFF_THRESH):
    """512x512 board image -> tuple of 64 entries (index = chess square), or None.
    `cache` (a dict) remembers each square's result so unchanged squares cost nothing."""
    pieces = [None] * 64
    for row, col, sq in split_squares(board_img):
        if cache is not None:
            digest = zlib.crc32(sq.tobytes())
            hit = cache.get((row, col))
            if hit is not None and hit[0] == digest:
                r = hit[1]
            else:
                r = classify_square(sq, templates, thresh, thr)
                cache[(row, col)] = (digest, r)
        else:
            r = classify_square(sq, templates, thresh, thr)
        if r == "?":
            return None
        pieces[display_to_square(row, col, flip)] = r
    return tuple(pieces)


def find_board(shot, light_bg, dark_bg, tol=22, min_side=150):
    """Locate the board in a (down-scaled) screenshot by its two square colours.
    Returns (x, y, side) in the screenshot's pixels, or None. Works wherever the window is,
    at any size - but only for an upright (not skewed) board in the same theme as calibration."""
    if light_bg is None or dark_bg is None:
        return None
    img = shot.astype(np.int16)
    mask = np.zeros(shot.shape[:2], np.uint8)
    for col in (light_bg, dark_bg):
        mask |= (np.abs(img - np.asarray(col, np.int16)).max(axis=2) <= tol).astype(np.uint8)
    mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, np.ones((5, 5), np.uint8))   # bridge 1-2px blurred seams
    n, _, stats, _ = cv2.connectedComponentsWithStats(mask)
    best, best_area = None, 0
    for i in range(1, n):
        x, y, w, h, area = (int(v) for v in stats[i])
        if min(w, h) < min_side or not 0.9 <= w / h <= 1.1 or area / (w * h) < 0.5:
            continue
        if area > best_area:
            best, best_area = (x, y, int(round((w + h) / 2))), area
    return best


HL_DIFF = 30   # how far a square's background must be from normal to count as "highlighted"


def read_highlights(board_img, light_bg, dark_bg, flip):
    """Squares whose background colour is not the normal light/dark colour. Sites paint the
    last move (from + to square) in a different colour, which tells us who moved last."""
    if light_bg is None or dark_bg is None:
        return set()
    out = set()
    for row, col, sq in split_squares(board_img):
        expected = light_bg if (row + col) % 2 == 0 else dark_bg   # top-left is always light
        if np.abs(corner_bg(sq) - expected).max() > HL_DIFF:
            out.add(display_to_square(row, col, flip))
    return out if len(out) <= 6 else set()     # too many = not highlights, something else


def load_calibration(path):
    data = np.load(path)
    return {
        "region": [int(v) for v in data["region"]],
        "quad": data["quad"].astype(np.float32) if "quad" in data.files else None,
        "templates": {t: data[t].astype(np.float32) for t in PIECE_TYPES},
        "thresh": ({t: float(v) for t, v in zip(PIECE_TYPES, data["thresh_by_type"])}
                   if "thresh_by_type" in data.files else float(data["thresh"])),
        "light_bg": data["light_bg"].astype(np.float32) if "light_bg" in data.files else None,
        "dark_bg": data["dark_bg"].astype(np.float32) if "dark_bg" in data.files else None,
    }


# =====================================================================================
#  Theme-independent board finding, and learning a new board/piece style by itself
# =====================================================================================
import glob
import os


def _cell_colour(img, x, y, s, r, c):
    """Background colour of cell (r, c) of a board whose top-left is (x, y) and squares are s px."""
    x0, y0 = x + c * s, y + r * s
    inset, size = max(2, int(s * 0.12)), max(2, int(s * 0.14))
    patches = []
    for fx, fy in ((0, 0), (1, 0), (0, 1), (1, 1)):
        px = int(round(x0 + inset + fx * (s - 2 * inset - size)))
        py = int(round(y0 + inset + fy * (s - 2 * inset - size)))
        patch = img[max(0, py):py + size, max(0, px):px + size]
        if patch.size == 0:
            return None
        patches.append(patch.reshape(-1, 3))
    return np.median(np.concatenate(patches), axis=0)


def _checker_check(img, x, y, side):
    """How checkerboard-like is the 8x8 grid at (x, y, side)? -> (fraction of good cells, contrast)."""
    s = side / 8.0
    h, w = img.shape[:2]
    if x < -3 or y < -3 or x + side > w + 3 or y + side > h + 3 or s < 8:
        return 0.0, 0.0
    cols, parity = [], []
    for r in range(8):
        for c in range(8):
            col = _cell_colour(img, x, y, s, r, c)
            if col is None:
                return 0.0, 0.0
            cols.append(col)
            parity.append((r + c) % 2)
    cols, parity = np.array(cols), np.array(parity)
    med = [np.median(cols[parity == p], axis=0) for p in (0, 1)]
    contrast = float(np.abs(med[0] - med[1]).max())
    good = 0
    for col, p in zip(cols, parity):
        if np.abs(col - med[p]).max() < np.abs(col - med[1 - p]).max():
            good += 1
    return good / 64.0, contrast


def _peaks(v, k, sep):
    """Indices of the k highest values of v, at least `sep` apart."""
    v = v.astype(np.float32).copy()
    out = []
    for _ in range(k):
        i = int(v.argmax())
        if v[i] <= 0:
            break
        out.append(i)
        v[max(0, i - sep):i + sep + 1] = 0
    return out


def find_board_generic(img, min_sq=12.0, max_sq=130.0, edge_step=16):
    """Find a chess board anywhere in a screenshot, whatever its colours or piece style.

    A board has 7 equally spaced vertical and 7 equally spaced horizontal square borders,
    all inside one 8s x 8s square. We search for the spacing s and position where sharp colour
    edges line up along those borders, then check the 8x8 cells really alternate between two
    colours. Returns (x, y, side) in the image's pixels, or None."""
    a = img.astype(np.int16)
    h, w = a.shape[:2]
    EX = (np.abs(a[:, 1:] - a[:, :-1]).max(axis=2) > edge_step).astype(np.uint8)    # h x (w-1)
    EY = (np.abs(a[1:, :] - a[:-1, :]).max(axis=2) > edge_step).astype(np.uint8)    # (h-1) x w
    EX = cv2.dilate(EX, np.ones((1, 3), np.uint8))          # tolerate 1px of blur
    EY = cv2.dilate(EY, np.ones((3, 1), np.uint8))
    CX = np.zeros((h + 1, w - 1), np.int32)
    CX[1:] = np.cumsum(EX, axis=0)                          # edges in rows a..b of column x = CX[b,x]-CX[a,x]
    CY = np.zeros((h - 1, w + 1), np.int32)
    CY[:, 1:] = np.cumsum(EY, axis=1)
    ex, ey = CX[h].astype(np.float32), CY[:, w].astype(np.float32)

    cands = []
    for s in np.arange(min_sq, max_sq, 0.25):
        offs = np.rint(np.arange(7) * s).astype(int)
        nx, ny = len(ex) - offs[-1], len(ey) - offs[-1]
        if nx <= 0 or ny <= 0:
            continue
        sx = sum(ex[o:o + nx] for o in offs)
        sy = sum(ey[o:o + ny] for o in offs)
        sep = max(2, int(s * 0.4))
        for px in _peaks(sx, 4, sep):
            for py in _peaks(sy, 4, sep):
                ya, yb = int(np.clip(round(py + 1 - s), 0, h)), int(np.clip(round(py + 1 + 7 * s), 0, h))
                xa, xb = int(np.clip(round(px + 1 - s), 0, w)), int(np.clip(round(px + 1 + 7 * s), 0, w))
                tot = 0
                for o in offs:
                    tot += int(CX[yb, px + o] - CX[ya, px + o]) + int(CY[py + o, xb] - CY[py + o, xa])
                cands.append((tot / (14 * 8 * s), float(s), px, py))
    cands.sort(reverse=True)

    tried = []
    for score, s, px, py in cands[:60]:
        if score < 0.3 or len(tried) >= 10:
            break
        if any(abs(s - t) / t < 0.04 and abs(px - tx) < s and abs(py - ty) < s for t, tx, ty in tried):
            continue
        tried.append((s, px, py))
        x, y, side = px + 1 - s, py + 1 - s, 8 * s
        good, contrast = _checker_check(img, x, y, side)
        if good >= 0.8 and contrast >= 18:
            return int(round(x)), int(round(y)), int(round(side))
    return None


def board_colors(board_img):
    """(top-left-class colour, other-class colour) of the squares in a flattened 512x512 board."""
    cols = {0: [], 1: []}
    for row, col, sq in split_squares(board_img):
        cols[(row + col) % 2].append(corner_bg(sq))
    return np.median(np.array(cols[0]), axis=0), np.median(np.array(cols[1]), axis=0)


# ---- learning a theme from a starting position ---------------------------------------
def _occupied(sq, thr):
    sil = silhouette(sq, thr)
    if sil.sum() < MIN_AREA:
        return False
    x, y, w, h = cv2.boundingRect(sil)
    return h >= 0.40 * SQ and w >= 0.30 * SQ


def start_pattern_errors(board_img, thr):
    """How many squares break the 'starting position' pattern (rows 1,2,7,8 full, the rest empty)?"""
    return sum(_occupied(sq, thr) != (row in (0, 1, 6, 7)) for row, col, sq in split_squares(board_img))


def learn_theme(board_img):
    """Learn what this board's pieces look like from a STARTING position (flattened 512x512).
    Returns (theme dict, None) or (None, reason)."""
    best_err, best_thr = None, None
    for thr in (40, 32, 26, 20, 16, 12):
        e = start_pattern_errors(board_img, thr)
        if best_err is None or e < best_err:
            best_err, best_thr = e, thr
    if best_err > 3:
        return None, "not a starting position"
    thr = best_thr
    flip = white_is_on_top(board_img, thr)

    sums = {t: np.zeros((SQ, SQ), np.float32) for t in PIECE_TYPES}
    counts = dict.fromkeys(PIECE_TYPES, 0)
    bright = {t: {True: [], False: []} for t in PIECE_TYPES}
    for row, col, sq in split_squares(board_img):
        want = start_piece(row, col, flip)
        if want is None:
            continue
        sil = silhouette(sq, thr)
        if sil.sum() < MIN_AREA:
            continue
        sums[want.lower()] += sil
        counts[want.lower()] += 1
        bright[want.lower()][want.isupper()].append(piece_brightness(sq, sil))
    if min(counts.values()) == 0 or any(not bright[t][c] for t in PIECE_TYPES for c in (True, False)):
        return None, "could not find every piece type"
    templates = {t: sums[t] / counts[t] for t in PIECE_TYPES}
    thresh = {t: (np.mean(bright[t][True]) + np.mean(bright[t][False])) / 2 for t in PIECE_TYPES}

    right = sum(classify_square(sq, templates, thresh, thr) == start_piece(row, col, flip)
                for row, col, sq in split_squares(board_img))
    if right < 62:
        return None, f"pieces not distinguishable enough ({right}/64 squares)"
    light, dark = board_colors(board_img)
    return {"templates": templates, "thresh": thresh, "thr": thr,
            "light_bg": light.astype(np.float32), "dark_bg": dark.astype(np.float32)}, None


# ---- theme library ------------------------------------------------------------------
def theme_from_calibration(calib):
    """Wrap an old calibration.npz as a theme."""
    return {"templates": calib["templates"], "thresh": calib["thresh"], "thr": DIFF_THRESH,
            "light_bg": calib.get("light_bg"), "dark_bg": calib.get("dark_bg"), "name": "calibration"}


def save_theme(theme, folder):
    os.makedirs(folder, exist_ok=True)
    n = len(glob.glob(os.path.join(folder, "theme-*.npz"))) + 1
    name = f"theme-{n}"
    np.savez(os.path.join(folder, name + ".npz"), thr=theme["thr"], light_bg=theme["light_bg"],
             dark_bg=theme["dark_bg"], thresh_by_type=np.array([theme["thresh"][t] for t in PIECE_TYPES]),
             **theme["templates"])
    theme["name"] = name
    return name


def load_themes(folder):
    themes = []
    for path in sorted(glob.glob(os.path.join(folder, "theme-*.npz"))):
        try:
            d = np.load(path)
            themes.append({"templates": {t: d[t].astype(np.float32) for t in PIECE_TYPES},
                           "thresh": {t: float(v) for t, v in zip(PIECE_TYPES, d["thresh_by_type"])},
                           "thr": int(d["thr"]), "light_bg": d["light_bg"], "dark_bg": d["dark_bg"],
                           "name": os.path.basename(path)[:-4]})
        except Exception:
            continue
    return themes


def match_theme(themes, light, dark, tol=40):
    """The saved theme whose square colours are closest to these (or None)."""
    best, best_d = None, tol + 1
    for t in themes:
        if t.get("light_bg") is None or t.get("dark_bg") is None:
            continue
        d = max(np.abs(light - t["light_bg"]).max(), np.abs(dark - t["dark_bg"]).max())
        if d < best_d:
            best, best_d = t, d
    return best


# =====================================================================================
#  Tracking a game from the standard starting position using only "empty / white / black"
# =====================================================================================
# Occupancy tuple (index = chess square): None = empty, True = white piece, False = black piece.
START_OCC = tuple(None if 2 <= chess.square_rank(s) <= 5 else chess.square_rank(s) <= 1 for s in range(64))
START_UNION = sum(1 << s for s in range(64) if START_OCC[s] is not None)    # which squares are occupied at the start

TONE_FEATURES = ("interior", "median", "p75", "p90")   # ways to measure "how bright is this piece"


def tone_features(sq, sil):
    """Several brightness measures of the piece on a square. Which one separates white from black
    best differs per theme (e.g. translucent glass pieces), so the best one is picked per game."""
    gray = cv2.cvtColor(sq, cv2.COLOR_BGR2GRAY).astype(np.float32)
    px = gray[sil > 0]
    inner = cv2.erode(sil, np.ones((9, 9), np.uint8))
    ip = gray[inner > 0] if int(inner.sum()) >= 30 else px
    return {"interior": float(ip.mean()), "median": float(np.median(px)),
            "p75": float(np.percentile(px, 75)), "p90": float(np.percentile(px, 90))}


def _piece_on(sq, thr):
    """Silhouette of the piece on this square, or None if the square is empty."""
    sil = silhouette(sq, thr)
    if sil.sum() < MIN_AREA:
        return None
    x, y, w, h = cv2.boundingRect(sil)
    if h < 0.40 * SQ or w < 0.30 * SQ:             # too small to be a piece (dot, label...)
        return None
    return sil


def read_tones(board_img, thr, feature, flip, cache=None):
    """Per chess square: None (empty) or the brightness 'tone' of the piece standing there."""
    tones = [None] * 64
    for row, col, sq in split_squares(board_img):
        if cache is not None:
            digest = zlib.crc32(sq.tobytes())
            hit = cache.get((row, col))
            if hit is not None and hit[0] == digest:
                v = hit[1]
            else:
                sil = _piece_on(sq, thr)
                v = None if sil is None else tone_features(sq, sil)[feature]
                cache[(row, col)] = (digest, v)
        else:
            sil = _piece_on(sq, thr)
            v = None if sil is None else tone_features(sq, sil)[feature]
        tones[display_to_square(row, col, flip)] = v
    return tuple(tones)


def read_occupancy(board_img, thr, cut, flip, cache=None, feature="interior"):
    """Occupancy tuple (None / True=white / False=black). Needs no knowledge of piece shapes."""
    return tuple(None if t is None else bool(t > cut)
                 for t in read_tones(board_img, thr, feature, flip, cache))


def learn_params(board_img, max_err=1):
    """From a STARTING position, work out (1) how to spot a piece against its square, (2) which
    brightness measure + cut-off best tells white from black (the brighter group is white),
    (3) which way up the board is. Returns ({'thr','cut','flip','feature'}, None) or (None, why)."""
    best_err, best_thr = None, None
    for thr in (40, 32, 26, 20, 16, 12):
        e = start_pattern_errors(board_img, thr)
        if best_err is None or e < best_err:
            best_err, best_thr = e, thr
    if best_err > max_err:
        return None, "not a starting position"
    top = {f: [] for f in TONE_FEATURES}
    bottom = {f: [] for f in TONE_FEATURES}
    for row, col, sq in split_squares(board_img):
        if row in (0, 1, 6, 7):
            sil = _piece_on(sq, best_thr)
            if sil is not None:
                for f, v in tone_features(sq, sil).items():
                    (top if row < 2 else bottom)[f].append(v)
    if len(top["median"]) < 14 or len(bottom["median"]) < 14:
        return None, "could not see all the pieces"
    best = None
    for f in TONE_FEATURES:
        mt, mb = float(np.mean(top[f])), float(np.mean(bottom[f]))
        white, black = (top[f], bottom[f]) if mt > mb else (bottom[f], top[f])
        gap = min(white) - max(black)                     # > 0: the two colours do not overlap at all
        score = gap / max(1.0, abs(mt - mb))
        if best is None or score > best[0]:
            best = (score, f, mt > mb, gap, (min(white) + max(black)) / 2, (mt + mb) / 2, abs(mt - mb))
    score, feature, flip, gap, mid_gap, mid_mean, sep = best
    if sep < 25:
        return None, "can't tell the two piece colours apart"
    cut = mid_gap if gap > 0 else mid_mean
    occ = read_occupancy(board_img, best_thr, cut, flip, feature=feature)
    if sum(o == s for o, s in zip(occ, START_OCC)) < 58:
        return None, "pieces not clear enough"
    return {"thr": best_thr, "cut": float(cut), "flip": bool(flip), "feature": feature}, None
