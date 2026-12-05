# Chess Screen Assistant

**Made by [hack3rzboyzo-svg](https://github.com/hack3rzboyzo-svg)**

![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-blue)
![Platform: macOS/Windows/Linux](https://img.shields.io/badge/platform-macOS%20%7C%20Windows%20%7C%20Linux-lightgrey)
![Engine: Stockfish](https://img.shields.io/badge/engine-Stockfish-green)

A Python tool that **watches a chess board on your screen**, works out the position, asks **Stockfish** for the best move, and **draws it on top of the board**: a blue frame on the square to move from and a green frame on the square to move to, plus a small label with the move and evaluation.

No browser extension, no site access. It only looks at your screen, so it works with any site or app that shows a standard chess board.

## Warning

> **Your account can get banned for this.** Using engine suggestions in a game against a person is cheating. Chess.com and Lichess run statistical fair-play checks and close accounts, usually permanently.
> 
![Docs/banned.jpg](Docs/banned.png)
>
> **The biggest risk factor is accuracy.** A run of 95–100% accuracy games with instant replies is a signature, not a coincidence. Full power below is the most accurate *and* the most detectable. The dumbness and speed controls exist to buy back a human-looking profile.
>
> Use it at your own risk. The author takes no responsibility for bans, closed accounts, or anything else.

## Fair play, and how not to get caught

Two separate questions: is it cheating, and will it get caught. It is cheating in any game against a human; that doesn't change. Getting caught is a statistics problem — chess.com never inspects your browser, it reviews your games afterwards.

| Signal | What makes it look human |
|---|---|
| Accuracy % | 70–85%, not 95+ |
| Time per move | Varied, long thinks, quick recaptures |
| Engine move match | Playing the 2nd and 3rd best move often |
| Opening repertoire | Not the same 12 moves every game |
| Strength vs. rating | Roughly flat with your account level |

This tool addresses all five. Dumbness controls the first three and the fourth; the opening book varies your first ten moves; the pacing varies your timing. Accuracy is the one you steer by hand — keep it in the 70s and 80s at your own rating.

## Features

- **Control window** — speed, dumbness, side, live preview, log, Start/Stop. No flags needed.
- **Finds the board by itself** anywhere on the main screen, at any size, in any colour theme.
- **Learns each game from the starting position**: which pieces are white and black, which way up the board is, which side you play.
- **Follows the game move by move**, including captures, castling, en passant, promotions, take-backs and a reply played before the screen was checked.
- **Exact rules state**, because it tracks from the start: castling rights, en passant and turn order are always right.
- **Only suggests on your turn.**
- **Paced, not instant.** The destination square stays grey with a countdown, then turns green. Optional hide-until-ready.
- **Dumbness meter (0–10)** that makes moves look weak without losing: auto-clamped when the position sharpens, mates in 1–3 always taken, every candidate inside a hard window from the best move.
- **Opening book** with eight mainlines so games differ.
- **Full power** for maximum strength, with a red ban warning in the window and on the overlay.
- **Click-through overlay**, so it never blocks your mouse.
  
![Docs/banned.jpg](Docs/menu.png)

## How it works

```mermaid
flowchart LR
    A[Screen capture<br/>mss] --> B[Find the 8x8 board<br/>OpenCV]
    B --> C[Starting position seen?<br/>learn colours + orientation]
    C --> D[Per square:<br/>empty / white / black]
    D --> E[Match the change to<br/>legal moves<br/>python-chess]
    E --> F[Stockfish<br/>multi-move analysis]
    F --> G[humanizer<br/>dumbness + pacing]
    G --> H[Overlay frames + label<br/>PySide6]
```

1. **Capture** the screen and **find the board** by looking for eight evenly spaced rows and columns of alternating colours.
2. When a **starting position** is on screen, learn to see the pieces and which colour is which, and start a fresh game.
3. After every change, read each square as _empty / white piece / black piece_ and find the one or two **legal moves** that explain it.
4. Give the position to **Stockfish**, take several candidates, and let the **humanizer** pick one and time it.

Because it never has to recognise piece _shapes_ while tracking, it copes with unusual and translucent board themes.

## Requirements

- **macOS**, Windows or Linux
- **Python 3.10+**
- **[Stockfish](https://stockfishchess.org/)** installed separately — not bundled
- Python packages: `mss`, `opencv-python-headless`, `numpy`, `python-chess`, `PySide6`

## Installation

No virtual environment, no build step. The launchers check for Python, install the packages into your user site, verify Stockfish, and only then start.

**Windows**

```bat
winget install Stockfish
```

Then double-click **`Start Chess Assistant.bat`**.

**macOS**

```bash
brew install stockfish
chmod +x "Start Chess Assistant.sh"        # once only
bash "Start Chess Assistant.sh"
```

`.sh` files don't run on double-click by default. To make them do so, right-click the file → **Get Info** → **Open with: Terminal**, then **Change All**.

**Linux**

```bash
sudo apt install stockfish
python3 -m pip install --user -r requirements.txt
python3 main.py
```

If pip refuses with `externally-managed-environment`, the launchers retry with `--break-system-packages` automatically. Doing it by hand:

```bash
python3 -m pip install --user --break-system-packages -r requirements.txt
```

### Allow screen capture (macOS)

**System Settings → Privacy & Security → Screen Recording**, enable your terminal (and Python, if listed), then **quit and reopen** the launcher. Without this macOS shows only your wallpaper.

![Docs/banned.jpg](Docs/applehelp.png)

## Usage
1. Run calibrate.py, note the script will always assume that the board is there so don't move your tabs.
2. 
 ![Docs/banned.jpg](Docs/Calibrate.png)

3. Start the tool. The control window opens.
4. Pick a speed. Keep dumbness at 6 unless you know better. Press **Start**.
5. **Start a new game** so the starting position is on screen (Be sure nothing is blocking the actual chess board). The log shows:
   

```
Board found at [224, 157, 750, 750].
Tracking this game from the starting position - suggestions for White.
```

4. Play. The destination square turns green when it is time to move. Press **Stop** when done.

      ![Docs/banned.jpg](Docs/overlay.png)

The preview thumbnail shows exactly what the tool sees. If it isn't your board, the capture box is wrong.

### Settings

| Control | Meaning |
| --- | --- |
| Speed | How long it waits before showing the move. `normal` = 4–8 s |
| Dumbness | How sloppy the moves look. `0` = engine, `10` = beginner. Locked to 0 under Full power |
| Full power | All cores, 2 GB hash, deep search, dumbness 0. Shows the red ban warning |
| Side | `auto` = whoever is at the bottom of the board |
| Hide the move until it is time | Keeps the destination square hidden until the countdown ends |
| Stockfish... | Point at the binary if it is not found automatically |

### Full power and the ban warning

Full power sets Stockfish to every CPU core with a 2 GB hash, raises the think budget to at least five seconds, and forces dumbness to 0. A red strip appears in the window and on the overlay:

```
FULL POWER - high accuracy, ban risk
```

That strip is the point. Full power plays near-perfect chess, and near-perfect chess is what fair-play detection looks for. Expect 95–100% accuracy and a high share of engine-top moves — fine for bot games, conspicuous in rated games. The dumbness slider unlocks again when Full power is off, so you can keep the strength and restore a human error rate.

### Command line

The window is the default. `--nogui` gives the terminal version with a text menu:

```bash
python main.py --nogui
python main.py --nogui --speed slow --dumbness 8
```

| Option | Meaning |
| --- | --- |
| `--nogui` | No window, terminal menu |
| `--speed instant\|fast\|normal\|slow\|fullpower` | Preselect a speed |
| `--dumbness 0-10` | Preselect dumbness |
| `--fullpower` | Preselect full power |
| `--profile max\|stealth\|human\|club` | Shortcut for dumbness 0 / 3 / 5 / 7 |
| `--hide-until-ready` | Hide the destination until it is time |
| `--color auto\|white\|black\|both` | Which side |
| `--engine PATH` | Path to Stockfish |
| `--time SECONDS` | Engine think budget (default `0.5`, forced ≥5 under full power) |
| `--interval MS` | Screen check interval (default `200`) |
| `--castling auto\|-\|KQkq` | Castling rights when joining mid-game |
| `--flip` / `--no-flip` | Force board orientation |
| `--calibration FILE` | File from `calibrate.py` |
| `--debug` | Verbose output and debug images |

## What you'll see

| On screen | Meaning |
| --- | --- |
| Blue frame | Square to move **from** |
| Grey frame | Square to move **to** — wait |
| Green frame (pulsing) | Move now |
| Red strip | Full power is on |
| Label above the board | Move and evaluation from your side, e.g. `Nf3  +0.35` |
| `Opponent's move...` | Waiting for the other side |

## Joining a game in progress

The default needs the **starting position**. Mid-game it can still read the position by **recognising piece shapes**, but only for a style it has already learned. Every starting position it sees is saved to `themes/` for later. Unknown style: it says _"Waiting for a new game"_. Castling rights can't be known mid-game — it assumes allowed if king and rook are home; override with `--castling -`.

## Skewed or rotated boards (optional)

Automatic finding needs an upright board. Otherwise:

```bash
python3 calibrate.py                 # needs the starting position
python3 calibrate.py --region-only   # re-pick corners any time
```

Drag a box round the board, drag the four corner handles onto the squares, press **Enter**. Writes `calibration.npz`, which `main.py` loads.

## Tips

- Keep the **whole board visible and uncovered**.
- Use the **main display**; only the primary screen is captured.
- Big clear board, no heavy arrows on it.
- New board style? Start a new game.
- Play **10+0 or slower**. Bullet defeats the pacing.
- If the log says `slow tick`, raise `--interval` to 300.
- On mobile, mirror the phone to the computer (`scrcpy` on Android, QuickTime or an AirPlay receiver on iOS) and run it on the mirror.

## Troubleshooting

| Problem | Fix |
| --- | --- |
| `Looking for a chess board on screen...` forever | Board hidden, too small, or on a second display. Check Screen Recording permission |
| Preview shows the wrong area | Something covers the board. Uncover it, press Stop, then Start |
| Frames land on the wrong squares | A misread got accepted. Press Stop then Start to re-read the live position |
| `Waiting for a new game...` | Started mid-game with an unknown style. Start a new game |
| `Lost track of the game...` | Board moved or covered. Start a new game |
| `Can't read board` | Position wasn't legal chess — usually a moved window. It re-finds the board |
| Stockfish not found | `winget install Stockfish` / `brew install stockfish`, or use the Stockfish... button |
| Moves detected but no suggestions | Opponent's turn, or wrong side. Set Side to `both` |

## Limitations

- Promotions assumed to be **queens**; an under-promotion desyncs the tracker.
- Only the **primary display**.
- Joining mid-game needs a previously learned style.
- No opponent-clock reading, so pacing is blind to your remaining time.
- Standard 8x8 board, no variants.

## Project structure

```
main.py                       control window, capture loop, tracking, engine, overlay
humanizer.py                  dumbness, pacing, opening book
chessvision.py                board finding, square reading, style learning
calibrate.py                  optional manual picker for skewed boards
Start Chess Assistant.bat     Windows launcher
Start Chess Assistant.sh      macOS/Linux launcher
requirements.txt              dependencies
themes/                       created automatically: learned styles
calibration.npz               created only by calibrate.py
```

## Credits

Built with [Stockfish](https://stockfishchess.org/), [python-chess](https://python-chess.readthedocs.io/), [OpenCV](https://opencv.org/), [mss](https://python-mss.readthedocs.io/), [PySide6](https://doc.qt.io/qtforpython-6/) and NumPy. Stockfish is a separate program under its own licence and is not distributed here.

## Author

[hack3rzboyzo-svg](https://github.com/hack3rzboyzo-svg)

## License

GPL-3.0. See [LICENSE](LICENSE). It uses [python-chess](https://python-chess.readthedocs.io/), also GPL-3.0, which is why this project is GPL too.
