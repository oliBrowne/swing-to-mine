"""Turn recorded sessions into 1 second training windows.

Reads data/raw/<person>/<session>.csv (+ .labels.csv) and returns

    X       float32 [N, 6, 100]   ax ay az gx gy gz, scaled (see SCALE below)
    y       int64   [N]           index into the class list
    person  str     [N]           "P01", ...
    session str     [N]           "s05", ...
    cue     int64   [N]           which cue the window came from (-1 = background)
    start   int64   [N]           first sample of the window (only with return_start=True)

How windows are picked:

* People react 0.3 to 2 s after the cue, so the label start time is not where
  the motion is. For each cue we find the gesture itself (the strongest burst
  of motion, see find_gesture) and cut windows around its start (the "onset").
* One-shot gestures (sword, place, swaps, jump): a few windows that all contain
  the whole motion, shifted a little so the model does not care exactly where
  in the window the gesture sits.
* mine: windows all along the chopping, because the board has to keep seeing
  "mine" for as long as the person keeps chopping.
* nothing: the IDLE cues, the gaps between cues (hand drifting back to rest),
  and whole sessions without a labels file (--look-minutes recordings).

Run it directly to see the counts:   python training/dataset.py
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
from labels import CLASSES, DROPPED_OLD_NAMES, OLD_NAMES, OPTIONAL_GESTURES  # noqa: E402

REPO = Path(__file__).resolve().parents[1]
RAW = REPO / "data" / "raw"

WINDOW = 100            # samples = 1 s at 100 Hz
CHANNELS = ["ax", "ay", "az", "gx", "gy", "gz"]

# Raw counts -> model input. The firmware must use the same numbers.
ACCEL_COUNTS_PER_G = 2048.0     # +-16 g range
GYRO_COUNTS_PER_DPS = 16.4      # +-2000 dps range
GYRO_UNIT_DPS = 250.0           # 250 deg/s becomes 1.0
SCALE = np.array([1 / ACCEL_COUNTS_PER_G] * 3
                 + [1 / (GYRO_COUNTS_PER_DPS * GYRO_UNIT_DPS)] * 3, dtype=np.float32)

# "Real motion" = turning faster than this, or shaking harder than this.
ONSET_GYRO_DPS = 120.0
ONSET_ACCEL_G = 0.45
BURST_GAP = 25                  # samples of quiet that separate two motions
PEAK_LEAD = 40                  # one-shot gestures start at most 0.4 s before their peak

# Cues where the person did nothing or did the wrong gesture (1-based cue
# number in the labels file), found by looking at the data on Nov 13.
# Nov 14: cues every leave-one-person-out model (3 seeds) got wrong, checked by
# plotting the motion around each cue (comments say what the plot shows).
BAD_CUES = {
    ("P01", "s01"): {3},
    ("P01", "s03"): {2},             # sword cue: 2 s of repeated swings, like chopping
    ("P01", "s04"): {29},            # swap_left cue, flicked right
    ("P01", "s05"): {10, 13},        # 10: sword cue, repeated swings; 13: swing comes after the next cue
    ("P01", "s06"): {61},
    ("P02", "s02"): {7, 22, 25, 26, 37},  # 7, 22: place cue, no real motion; 26: swap_right cue, two long swings like a sword
    ("P02", "s07"): {9},             # place cue, no real motion
    ("P02", "s09"): {25},
    ("P02", "s15"): {11, 12, 20},    # 11: swap_right cue, looks like a sword; 20: sword cue, 2+ s of chopping
    ("P07", "s2"): {1, 2, 32, 33},   # swap_left, swap_left, swap_right, swap_left
    ("P10", "s32"): {24, 59, 70},    # 24: swap_left cut in half by a board restart; 59, 70: sword cue, a short forward jab like his place
    ("P11", "s33"): {10, 17},        # 10: sword cue, a hotbar-style flick; 17: swap_left cue, flicked right first, then 3 more flicks
    ("P11", "s34"): {24, 32},        # 24: swap_left cue, flicked right; 32: sword cue, a flick like swap_right
}

# Where each window starts, in samples relative to the motion onset.
ONE_SHOT_SHIFTS = (-35, -27, -20, -12, -5)
MINE_SHIFTS = (-20, -5, 10, 25, 40, 55, 70, 85, 100)


def class_list(with_jump: bool = False) -> list[str]:
    return CLASSES + (OPTIONAL_GESTURES if with_jump else [])


RESET_GAP_MS = 10_000      # gap put in where the board restarted mid-session


def _reset_offsets(t):
    """If the board restarted mid-session its clock starts again near 0 (P10/s32).

    Returns (offset per piece, piece number per sample); adding them makes time
    keep going up, with a RESET_GAP_MS gap so no window spans the restart.
    """
    piece = np.r_[0, np.cumsum(np.diff(t) < 0)]
    offsets = [0]
    for k in range(1, piece[-1] + 1 if len(t) else 1):
        last = t[piece == k - 1][-1] + offsets[-1]
        offsets.append(int(last + RESET_GAP_MS - t[piece == k][0]))
    return np.array(offsets, dtype=np.int64), piece


def load_labels(csv_path: Path) -> pd.DataFrame:
    """The session's cues, on the same (restart-corrected) clock as load_session."""
    labels_path = csv_path.with_name(csv_path.stem + ".labels.csv")
    if not labels_path.exists():
        return pd.DataFrame(columns=["start_ms", "end_ms", "label"])
    labels = pd.read_csv(labels_path)
    offsets, _ = _reset_offsets(pd.read_csv(csv_path, comment="#")["t_ms"].to_numpy(dtype=np.int64))
    if len(offsets) > 1 and len(labels):
        # Cues follow the board clock too: a drop in start_ms = the same restart.
        piece = np.minimum(np.r_[0, np.cumsum(np.diff(labels["start_ms"]) < 0)], len(offsets) - 1)
        labels["start_ms"] += offsets[piece]
        labels["end_ms"] += offsets[piece]
    return labels


def load_session(csv_path: Path):
    """Returns (t_ms, scaled [T, 6], motion strength [T]).

    Motion strength is 1.0 at the "real motion" threshold; moving = strength > 1.
    """
    d = pd.read_csv(csv_path, comment="#")
    t = d["t_ms"].to_numpy(dtype=np.int64)
    offsets, piece = _reset_offsets(t)
    t = t + offsets[piece]
    v = d[CHANNELS].to_numpy(dtype=np.float32) * SCALE

    gyro_dps = np.linalg.norm(v[:, 3:], axis=1) * GYRO_UNIT_DPS
    accel = v[:, :3]
    kernel = np.ones(50) / 50                       # 0.5 s average = gravity
    slow = np.stack([np.convolve(accel[:, i], kernel, "same") for i in range(3)], axis=1)
    shake_g = np.linalg.norm(accel - slow, axis=1)
    strength = np.maximum(gyro_dps / ONSET_GYRO_DPS, shake_g / ONSET_ACCEL_G)
    return t, v, strength


def find_gesture(strength, lo, hi, longest: bool):
    """Where the gesture is inside one cue: (first sample, last sample), or None.

    The hand is often still moving when a cue appears (drifting back from the
    previous gesture), so "first motion after the cue" picks up the wrong
    thing. Instead, split the motion into bursts (separated by 0.25 s of quiet)
    and take the strongest burst, or for mine the one with the most motion.
    """
    active = np.flatnonzero(strength[lo:hi] > 1.0)
    if len(active) == 0:
        return None
    breaks = np.flatnonzero(np.diff(active) > BURST_GAP) + 1
    bursts = np.split(active, breaks)
    if longest:
        best = max(bursts, key=len)
    else:
        peak = [strength[lo + b].max() for b in bursts]
        k = int(np.argmax(peak))
        # A jab is "out, then back": if a burst at least half as strong ends
        # less than 0.6 s before the strongest one, the gesture started there.
        while k > 0 and peak[k - 1] >= 0.5 * peak[k] and bursts[k][0] - bursts[k - 1][-1] < 60:
            k -= 1
        best = bursts[k]
        # If the hand never stopped between the previous motion and this gesture,
        # the burst starts long before the swing itself: start at most
        # PEAK_LEAD samples before the burst's strongest point.
        top = best[int(np.argmax(strength[lo + best]))]
        if top - best[0] > PEAK_LEAD:
            return lo + top - PEAK_LEAD, lo + best[-1]
    return lo + best[0], lo + best[-1]


def _window(t, v, start):
    """One [6, 100] window, or None if it runs off the file or has a time gap."""
    if start < 0 or start + WINDOW > len(v):
        return None
    if t[start + WINDOW - 1] - t[start] > 1100:     # dropped samples / clock jump
        return None
    return v[start:start + WINDOW].T


def session_windows(csv_path: Path, with_jump: bool = False):
    """Yields (window, class_index, cue_number, first_sample) for one session."""
    classes = class_list(with_jump)
    person, session = csv_path.parent.name, csv_path.stem
    t, v, strength = load_session(csv_path)
    labels = load_labels(csv_path)

    # No cues at all = a look-around recording: everything is "nothing".
    if len(labels) == 0:
        for start in range(0, len(v) - WINDOW, 25):
            w = _window(t, v, start)
            if w is not None:
                yield w, 0, -1, start
        return

    bad = BAD_CUES.get((person, session), set())
    starts = labels["start_ms"].tolist() + [int(t[-1])]
    busy = np.zeros(len(t), dtype=bool)             # near any cue

    for i, row in labels.iterrows():
        label = OLD_NAMES.get(row["label"], row["label"])
        cue_end = min(starts[i + 1], row["start_ms"] + 4500)
        busy[np.searchsorted(t, row["start_ms"] - 200):np.searchsorted(t, cue_end)] = True

        if (i + 1) in bad or label in DROPPED_OLD_NAMES or label not in classes:
            continue
        index = classes.index(label)

        if label == "nothing":
            first = np.searchsorted(t, row["start_ms"] + 300)
            for start in range(first, first + 151, 50):
                w = _window(t, v, start)
                if w is not None:
                    yield w, 0, i + 1, start
            continue

        lo = np.searchsorted(t, row["start_ms"] + 200)
        hi = np.searchsorted(t, min(starts[i + 1], row["start_ms"] + 3500))
        found = find_gesture(strength, lo, hi, longest=(label == "mine"))
        if found is None:                           # no motion found: skip the cue
            continue
        onset, last = found

        if label == "mine":                         # last = where the chopping stops
            for shift in MINE_SHIFTS:
                start = onset + shift
                if start + WINDOW - 30 > last:      # mostly past the chopping
                    break
                w = _window(t, v, start)
                if w is not None:
                    yield w, index, i + 1, start
        else:
            for shift in ONE_SHOT_SHIFTS:
                w = _window(t, v, onset + shift)
                if w is not None:
                    yield w, index, i + 1, onset + shift

    # Gaps between cues: the hand drifting back to rest, fidgeting.
    for start in range(0, len(v) - WINDOW, 50):
        if not busy[start:start + WINDOW].any():
            w = _window(t, v, start)
            if w is not None:
                yield w, 0, -1, start


def load_all(with_jump: bool = False, raw_dir: Path = RAW, return_start: bool = False):
    X, y, person, session, cue, first = [], [], [], [], [], []
    for csv_path in sorted(raw_dir.glob("P*/s*.csv")):
        if csv_path.name.endswith(".labels.csv"):
            continue
        for w, index, cue_number, start in session_windows(csv_path, with_jump):
            X.append(w)
            y.append(index)
            person.append(csv_path.parent.name)
            session.append(csv_path.stem)
            cue.append(cue_number)
            first.append(start)
    out = (np.stack(X).astype(np.float32), np.array(y, dtype=np.int64),
           np.array(person), np.array(session), np.array(cue, dtype=np.int64))
    return out + (np.array(first, dtype=np.int64),) if return_start else out


BACKGROUND_BLOCK = 2000     # samples (20 s): background windows are split in blocks this long


def split_groups(person, session, cue, start):
    """A group id per window: windows in one group must go to the same side of a split.

    Windows of one cue overlap a lot (they are shifted copies of one gesture),
    and background windows are cut every 0.25-0.5 s, so a split by single
    windows would put near-copies in both train and validation. Instead, a cue
    is one group, and background windows (cue -1, including whole look-around
    sessions) are grouped in BACKGROUND_BLOCK-long stretches of their session.
    """
    keys = [f"{p}/{s}/cue{c}" if c >= 0 else f"{p}/{s}/bg{b // BACKGROUND_BLOCK}"
            for p, s, c, b in zip(person, session, cue, start)]
    _, group = np.unique(keys, return_inverse=True)
    return group


def split_80_20(y, group, val_share: float = 0.2, seed: int = 0):
    """Boolean mask of validation windows: about val_share of each class's windows,
    taking whole groups (see split_groups), picked at random with `seed`."""
    rng = np.random.default_rng(seed)
    val = np.zeros(len(y), dtype=bool)
    for c in np.unique(y):
        groups = np.unique(group[y == c])
        rng.shuffle(groups)
        target, taken = val_share * (y == c).sum(), 0
        for g in groups:
            if taken >= target:
                break
            members = (group == g) & (y == c)
            val |= members
            taken += members.sum()
    return val


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--with-jump", action="store_true", help="count jump as a class")
    args = ap.parse_args()

    classes = class_list(args.with_jump)
    X, y, person, session, cue = load_all(args.with_jump)
    print(f"{len(X)} windows, shape {X.shape[1:]}")
    table = pd.crosstab(pd.Series(person, name="person"),
                        pd.Series([classes[i] for i in y], name="class"))
    print(table[[c for c in classes if c in table.columns]].to_string())


if __name__ == "__main__":
    main()
