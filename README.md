# Chess Screen Assistant

**Made by [hack3rzboyzo-svg](https://github.com/hack3rzboyzo-svg)**

![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-blue)
![Platform: macOS](https://img.shields.io/badge/platform-macOS-lightgrey)
![Engine: Stockfish](https://img.shields.io/badge/engine-Stockfish-green)

A Python tool that **watches a chess board on your screen**, works out the position, asks **Stockfish** for the best move, and **draws it on top of the board**: a blue frame on the square to move from and a green frame on the square to move to, plus a small label with the move and evaluation.

It needs no browser extension and no access to any website. It only looks at your screen, so it works with any site or app that shows a standard chess board.

> [!WARNING]
> **Your account can and will get banned if you misuse this.**
> Using engine suggestions in a game against another person is cheating. Chess.com, Lichess and other platforms detect it and close accounts, usually permanently. Use this tool only for bot games, practice, analysis and study.
> You use it entirely at your own risk. The author takes no responsibility for bans, closed accounts or anything else that happens as a result of misusing it.

<!-- Add a screenshot or GIF here, e.g. ![Demo](docs/demo.gif) -->
![Docs/overlay.jpg](Docs/overlay.png)



---

## Fair play: please read first

This project is meant for **learning and analysis**: playing against bots, practising, reviewing your own games, and studying openings.

**Do not use it in rated or live games against other people.** Getting engine help in a game against a human breaks the fair-play rules of chess.com, Lichess and every other major platform. Those sites detect it, and **accounts that are caught get banned**. It is also unfair to your opponent. If you play a friend, only do it with their knowledge and agreement.

![Docs/banned.jpg](Docs/banned.png)
---

## Features

- **Finds the board by itself** anywhere on the main screen, at any size, in any colour theme. Move or resize the window and it finds the board again.
- **Learns each game from the starting position.** It works out which pieces are white and which are black from their brightness, which way up the board is, and which side you are playing (the colour at the bottom).
- **Follows the game move by move**, including captures, castling, en passant, promotions (assumed to be queens), take-backs, and a reply played before the screen was checked.
- **Exact rules state.** Because it tracks from the start, castling rights, en passant and whose turn it is are always right.
- **Only suggests on your turn.** On the opponent's turn the label says "Opponent's move...".
- **Fast.** It reads only the squares that changed and skips work while the board is still.
- **Click-through overlay**, so it never gets in the way of your mouse.

---

## How it works

```mermaid
flowchart LR
    A[Screen capture<br/>mss] --> B[Find the 8x8 board<br/>OpenCV]
    B --> C[Starting position seen?<br/>learn colours + orientation]
    C --> D[Per square:<br/>empty / white / black]
    D --> E[Match the change to<br/>legal moves<br/>python-chess]
    E --> F[Stockfish<br/>best move]
    F --> G[Overlay frames + label<br/>PySide6]
```

1. **Capture** the screen and **find the board** by looking for the repeating pattern of eight evenly spaced columns and rows of alternating colours.
2. When a **starting position** is on screen, learn how to see the pieces and which colour is which, and start a fresh game.
3. After every change, read each square as *empty / white piece / black piece* and find the one or two **legal moves** that explain the change.
4. Give the resulting position to **Stockfish** and draw its best move.

Because it never has to recognise piece *shapes* while tracking, it copes with unusual and translucent board themes.

---

## Requirements

- **macOS** (developed and tested there; the capture and overlay code may work elsewhere but is untested)
- **Python 3.10+**
- **[Stockfish](https://stockfishchess.org/)** installed separately (it is not bundled)
- Python packages: `mss`, `opencv-python-headless`, `numpy`, `python-chess`, `PySide6`

---

## Installation

```bash
# 1. Install Stockfish
brew install stockfish

# 2. Get the code
git clone https://github.com/hack3rzboyzo-svg/<repo-name>.git
cd <repo-name>

# 3. Create a virtual environment and install the packages
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

### Allow screen capture (macOS)

Go to **System Settings → Privacy & Security → Screen Recording**, switch on your terminal app (Terminal, iTerm, VS Code...), then **quit and reopen the terminal**. Without this, macOS shows the script only your wallpaper and no windows.

---

## Usage

1. Open a chess board in your browser or an app. Using a bot or practice game is ideal.
2. In a terminal, from the project folder:

   ```bash
   python3 main.py
   ```

3. **Start a new game** so the starting position is on screen. You should see:

   ```
   Board found at [224, 157, 750, 750].
   Tracking this game from the starting position - suggestions for White.
   ```

4. Play. On your turn, frames and a label appear on the board. Press **Ctrl+C** in the terminal to stop.

> **Tip:** start the script at the beginning of a game, or have the starting position showing when you launch it. See [Joining a game in progress](#joining-a-game-in-progress) for the alternative.
> 
> ![Docs/Calibrate.jpg](Docs/Calibrate.png)

### Options

| Option | Meaning |
| --- | --- |
| `--color auto\|white\|black\|both` | Which side to suggest for. `auto` (default) = whoever is at the bottom of the board. `both` = whoever is to move. |
| `--engine PATH` | Path to the Stockfish binary, if it is not found automatically. |
| `--time SECONDS` | How long Stockfish thinks per move (default `0.25`). Lower is faster, higher is stronger. |
| `--interval MS` | Milliseconds between screen checks (default `200`). |
| `--castling auto\|-\|KQkq` | Castling rights when joining a game in progress (see below). |
| `--flip` / `--no-flip` | Force the board orientation. Only affects joining a game in progress; normally detected automatically. |
| `--calibration FILE` | Optional calibration file from `calibrate.py`. |
| `--debug` | Extra output, and saves `debug_board.png` / `debug_capture.png` when squares can't be read. |

Examples:

```bash
python3 main.py                    # suggestions for whichever side is at the bottom
python3 main.py --color both       # suggestions for whoever is to move
python3 main.py --time 0.1         # quicker, slightly weaker suggestions
python3 main.py --engine /opt/homebrew/bin/stockfish
```

---

## What you'll see

| On screen | Meaning |
| --- | --- |
| Blue frame | The square to move **from** |
| Green frame | The square to move **to** |
| Label above the board | Best move and evaluation from your side's point of view, e.g. `Nf3  +0.35` |
| `Opponent's move...` | Waiting for the other side |
| `Waiting for a new game...` | Not following a game yet. Start a new game. |

![Docs/overlay.jpg](Docs/overlay.png)

The terminal also prints each move it detected and the position as FEN, which is handy for checking it matches the real board.

---

## Joining a game in progress

The default mode needs to see the **starting position**. If you launch the script mid-game, it can still read the position by **recognising piece shapes**, but only if it has already learned how your pieces look.

- Every time it sees a starting position, it also saves that board and piece style into a `themes/` folder next to the scripts, so it is recognised in future sessions.
- If the style is unknown, it shows *"Waiting for a new game"*. Start one new game and it learns the style.
- When joining mid-game, castling rights can't be known. By default it assumes castling is allowed if the king and rook are on their home squares. Use `--castling -` for none, or letters such as `--castling Kq`.

---

## Skewed or rotated boards (optional)

Automatic finding works for an upright board. For a skewed or rotated one, run the manual picker once:

```bash
python3 calibrate.py              # needs the starting position on screen
python3 calibrate.py --region-only   # re-pick the corners at any point in a game
```

Drag a box roughly round the board, then drag the four corner handles until the green grid sits on the squares. Press **Enter** or click **Confirm**. This saves `calibration.npz`, which `main.py` picks up automatically.

---

## Tips for best results

- Keep the **whole board visible and uncovered**. Don't let the terminal, Preview or another window sit on top of it.
- Use the **main display**. Only the primary screen is captured.
- A big, clear board works best. Avoid heavy arrows or drawings on the board.
- If your board style changes (a new theme), just start a new game.
- Lower `--time` if suggestions feel slow.

---

## Troubleshooting

| Problem | Likely cause and fix |
| --- | --- |
| Nothing happens and the terminal says `Looking for a chess board on screen...` | The board is hidden, too small, or on a secondary display. Bring it to the main screen. Also check the Screen Recording permission. |
| `Waiting for a new game - I follow games from the starting position` | You started mid-game with an unknown board style. Start a new game. |
| `Lost track of the game - start a new game...` | The board moved, was covered, or a move couldn't be explained. Start a new game. |
| Label says `Can't read board` | The position it read isn't legal chess, usually because the window moved or the style changed. It looks for the board again automatically. |
| `Stockfish not found` | Run `brew install stockfish`, or pass `--engine /path/to/stockfish`. |
| Suggestions never appear but moves are detected | It may be the opponent's turn, or `--color` is set to the wrong side. Try `--color both`. |
| Everything looks wrong after changing windows | Keep the chess window in one place while playing. If you made it skewed, re-run `calibrate.py`. |

---

## Limitations

- Promotions are assumed to be **queens**. An under-promotion will put the tracker out of step.
- Only the **primary display** is used.
- Joining a game in progress needs a previously learned piece style.
- Developed on macOS. The click-through overlay and screen permissions are macOS-specific in places.
- It reads a standard 8x8 board with standard piece placement (no chess variants).

---

## Project structure

```
main.py            the assistant: capture loop, game tracking, Stockfish, overlay
chessvision.py     vision helpers: board finding, square reading, style learning
calibrate.py       optional manual board picker for skewed/rotated boards
requirements.txt   Python dependencies
themes/            created automatically: saved board/piece styles
calibration.npz    created only if you run calibrate.py
```

---

## Credits

Built with [Stockfish](https://stockfishchess.org/), [python-chess](https://python-chess.readthedocs.io/), [OpenCV](https://opencv.org/), [mss](https://python-mss.readthedocs.io/), [PySide6](https://doc.qt.io/qtforpython-6/) and NumPy. Stockfish is a separate program under its own licence and is not distributed with this project.

## Author

Made by [hack3rzboyzo-svg](https://github.com/hack3rzboyzo-svg).

## License

Copyright (C) 2026 hack3rzboyzo-svg

This project is free software, released under the **GNU General Public License v3.0**. See the [LICENSE](LICENSE) file for the full text. In short: you can use, study, change and share it, but if you share a modified version it must stay open source under the same license.

It uses [python-chess](https://python-chess.readthedocs.io/), which is also GPL-3.0 licensed, and that is why this project uses the GPL too.
