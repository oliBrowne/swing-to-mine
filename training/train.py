"""Train the gesture model on all recorded data with an 80/20 train/validation split.

    python training/train.py                 # 80% train, 20% validation, plots + model
    python training/train.py --refit-all     # same report, then save a model trained on 100%
    python training/train.py --lopo          # the old test: leave one person out
    python training/train.py --with-jump     # jump as a 7th class
    python training/train.py --width tiny    # smaller model
    python training/train.py --pool avg      # the first model's pooling (default: max)

The 80/20 split uses every session in data/raw, including look-around idle
sessions (recorded with record.py --look-minutes; they have no cues, so every
window is "nothing"). It splits by whole cue, not by single window: one cue's
windows are shifted copies of the same gesture, so splitting them would put
near-copies on both sides and make the score look better than it is.
Background stretches (gaps between cues, look-around sessions) go in 20 s
blocks. Each class gets about 20% of its windows in validation.

Note this split mixes people: the same person is in train and validation. The
harder test, a stranger picking up the board, is --lopo.

Writes to training/out/:
    gesture_<width>.pt              weights + class list + pooling + input scaling (export.py reads it)
    confusion_matrix_<width>.png    validation windows: what was done vs what the model said
    loss_<width>.png                train and validation loss per epoch, validation accuracy
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import numpy as np
import torch
from torch import nn

sys.path.insert(0, str(Path(__file__).resolve().parent))
from dataset import SCALE, class_list, load_all, split_80_20, split_groups  # noqa: E402
from model import POOLS, WIDTHS, GestureNet, count_parameters  # noqa: E402

OUT = Path(__file__).resolve().parent / "out"
MIN_TEST_WINDOWS = 200      # people with less data than this are train-only in --lopo


def augment(x: torch.Tensor) -> torch.Tensor:
    """Small random changes so the model does not memorise two people's hands."""
    n = x.shape[0]
    x = x * (0.8 + 0.4 * torch.rand(n, 1, 1))              # stronger / weaker motion
    x = x + 0.02 * torch.randn_like(x)                     # sensor noise
    # Board held at a slightly different angle: rotate accel and gyro together
    # by up to ~15 degrees around a random axis.
    axis = torch.nn.functional.normalize(torch.randn(n, 3), dim=1)
    angle = (torch.rand(n) - 0.5) * 2 * 0.26
    K = torch.zeros(n, 3, 3)
    K[:, 0, 1], K[:, 0, 2] = -axis[:, 2], axis[:, 1]
    K[:, 1, 0], K[:, 1, 2] = axis[:, 2], -axis[:, 0]
    K[:, 2, 0], K[:, 2, 1] = -axis[:, 1], axis[:, 0]
    s, c = torch.sin(angle)[:, None, None], torch.cos(angle)[:, None, None]
    R = torch.eye(3) + s * K + (1 - c) * (K @ K)
    return torch.cat([R @ x[:, :3], R @ x[:, 3:]], dim=1)


def fit(X, y, n_classes, width, epochs, seed, pool="max", model=None, lr=3e-3,
        val=None, history=None):
    """Train a new GestureNet, or keep training `model` (fine-tuning after pruning).

    With `val=(X_val, y_val)` and a `history` dict, appends per epoch:
    train_loss (mean over the epoch's batches, augmented), val_loss, val_acc.
    """
    torch.manual_seed(seed)
    model = model if model is not None else GestureNet(n_classes, width, pool)
    X, y = torch.from_numpy(X), torch.from_numpy(y)
    if val is not None:
        Xv, yv = torch.from_numpy(val[0]), torch.from_numpy(val[1])

    # Rare classes count more, so "nothing" (most of the data) cannot drown them.
    counts = torch.bincount(y, minlength=n_classes).float().clamp(min=1)
    loss_fn = nn.CrossEntropyLoss(weight=(counts.sum() / counts / n_classes).clamp(max=5),
                                  label_smoothing=0.05)
    opt = torch.optim.AdamW(model.parameters(), lr=lr, weight_decay=1e-3)
    steps = epochs * ((len(X) + 63) // 64)
    sched = torch.optim.lr_scheduler.OneCycleLR(opt, max_lr=lr, total_steps=steps)

    for epoch in range(epochs):
        model.train()
        total, seen = 0.0, 0
        order = torch.randperm(len(X))
        for i in range(0, len(X), 64):
            batch = order[i:i + 64]
            if len(batch) < 2:
                continue
            loss = loss_fn(model(augment(X[batch])), y[batch])
            opt.zero_grad()
            loss.backward()
            opt.step()
            sched.step()
            total += loss.item() * len(batch)
            seen += len(batch)
        if history is not None:
            history.setdefault("train_loss", []).append(total / max(seen, 1))
            if val is not None:
                model.eval()
                with torch.no_grad():
                    logits = model(Xv)
                history.setdefault("val_loss", []).append(loss_fn(logits, yv).item())
                history.setdefault("val_acc", []).append((logits.argmax(1) == yv).float().mean().item())
                print(f"  epoch {epoch + 1:3d}/{epochs}  train loss {history['train_loss'][-1]:.3f}  "
                      f"val loss {history['val_loss'][-1]:.3f}  val acc {100 * history['val_acc'][-1]:.1f}%")
    return model.eval()


@torch.no_grad()
def predict(model, X):
    return model(torch.from_numpy(X)).argmax(dim=1).numpy()


def confusion(truth, guess, n):
    table = np.zeros((n, n), dtype=int)
    np.add.at(table, (truth, guess), 1)
    return table


def report(name, truth, guess, classes):
    table = confusion(truth, guess, len(classes))
    recall = table.diagonal() / table.sum(axis=1).clip(min=1)
    print(f"\n{name}: {100 * (truth == guess).mean():.1f}% of windows right")
    print("  rows = what the person did, columns = what the model said")
    print("  " + " " * 11 + " ".join(f"{c[:7]:>7s}" for c in classes) + "   right")
    for i, c in enumerate(classes):
        print(f"  {c:11s}" + " ".join(f"{v:7d}" for v in table[i]) + f"   {100 * recall[i]:4.0f}%")
    return recall


def plot_confusion(table, classes, title, path):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    share = table / table.sum(axis=1, keepdims=True).clip(min=1)
    fig, ax = plt.subplots(figsize=(7.5, 6.5))
    im = ax.imshow(share, cmap="Blues", vmin=0, vmax=1)
    for i in range(len(classes)):
        for j in range(len(classes)):
            ax.text(j, i, f"{table[i, j]}\n{100 * share[i, j]:.0f}%", ha="center", va="center",
                    fontsize=8, color="white" if share[i, j] > 0.6 else "black")
    ax.set_xticks(range(len(classes)), classes, rotation=35, ha="right")
    ax.set_yticks(range(len(classes)), classes)
    ax.set_xlabel("what the model said")
    ax.set_ylabel("what the person did")
    ax.set_title(title)
    fig.colorbar(im, ax=ax, fraction=0.046, label="share of the row")
    fig.tight_layout()
    fig.savefig(path, dpi=150)
    plt.close(fig)


def plot_history(history, title, path):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    epochs = range(1, len(history["train_loss"]) + 1)
    fig, (a1, a2) = plt.subplots(1, 2, figsize=(11, 4))
    a1.plot(epochs, history["train_loss"], label="train (augmented)")
    a1.plot(epochs, history["val_loss"], label="validation")
    a1.set_xlabel("epoch")
    a1.set_ylabel("loss (weighted cross-entropy)")
    a1.set_title("Loss")
    a1.legend()
    a1.grid(alpha=0.3)
    a2.plot(epochs, [100 * a for a in history["val_acc"]], color="tab:green")
    a2.set_xlabel("epoch")
    a2.set_ylabel("% of validation windows right")
    a2.set_title("Validation accuracy")
    a2.grid(alpha=0.3)
    fig.suptitle(title)
    fig.tight_layout()
    fig.savefig(path, dpi=150)
    plt.close(fig)


def save_model(model, args, classes, path):
    OUT.mkdir(exist_ok=True)
    torch.save({"state_dict": model.state_dict(), "classes": classes, "width": args.width,
                "pool": args.pool, "input_scale": SCALE.tolist()}, path)
    print(f"saved {path.relative_to(Path.cwd()) if path.is_relative_to(Path.cwd()) else path}")


def run_split(args, classes, X, y, person, session, cue, start):
    """80/20 split by cue / background block, train, report, plot, save."""
    group = split_groups(person, session, cue, start)
    val = split_80_20(y, group, 0.2, args.seed)
    print(f"\n80/20 split (seed {args.seed}): {(~val).sum()} train, {val.sum()} validation windows")
    print(f"  {'class':11s} {'train':>6s} {'val':>6s}")
    for i, c in enumerate(classes):
        print(f"  {c:11s} {(~val & (y == i)).sum():6d} {(val & (y == i)).sum():6d}")
    # Look-around idle = windows from sessions without a single cue.
    sess = np.array([f"{p}/{s}" for p, s in zip(person, session)])
    look = ~np.isin(sess, np.unique(sess[cue >= 0]))
    if look.any():
        print(f"  look-around idle sessions (no cues): {look.sum()} windows, "
              f"{(look & val).sum()} of them in validation")

    print(f"\ntraining on {(~val).sum()} windows, {args.epochs} epochs")
    history = {}
    model = fit(X[~val], y[~val], len(classes), args.width, args.epochs, args.seed, args.pool,
                val=(X[val], y[val]), history=history)

    guess = predict(model, X[val])
    report("validation (20%)", y[val], guess, classes)
    for who in sorted(set(person[val])):
        m = person[val] == who
        print(f"  {who}: {100 * (guess[m] == y[val][m]).mean():.1f}% of {m.sum()} validation windows")
    if look.any():
        m = look[val]
        if m.any():
            print(f"  look-around idle: {100 * (guess[m] == 0).mean():.1f}% of {m.sum()} "
                  "validation windows called nothing")

    OUT.mkdir(exist_ok=True)
    acc = 100 * (guess == y[val]).mean()
    name = f"model '{args.width}', {args.pool} pooling, seed {args.seed}"
    cm_path, loss_path = OUT / f"confusion_matrix_{args.width}.png", OUT / f"loss_{args.width}.png"
    plot_confusion(confusion(y[val], guess, len(classes)), classes,
                   f"Validation: {acc:.1f}% of {val.sum()} windows right\n{name}", cm_path)
    plot_history(history, name, loss_path)
    print(f"\nsaved {cm_path}\nsaved {loss_path}")

    if args.no_save:
        return
    if args.refit_all:
        print(f"\ntraining again on all {len(X)} windows (--refit-all)")
        model = fit(X, y, len(classes), args.width, args.epochs, args.seed, args.pool)
    save_model(model, args, classes, OUT / f"gesture_{args.width}.pt")


def run_lopo(args, classes, X, y, person):
    """Leave one person out: train on everyone else, test on that person."""
    recalls = []
    for who in sorted(set(person)):
        test = person == who
        if test.sum() < MIN_TEST_WINDOWS:
            print(f"\n{who}: only {test.sum()} windows, used for training only")
            continue
        if len(set(person[~test])) == 0:
            continue
        model = fit(X[~test], y[~test], len(classes), args.width, args.epochs, args.seed, args.pool)
        recalls.append(report(f"never saw {who}", y[test], predict(model, X[test]), classes))

    if recalls:
        mean = np.mean(recalls, axis=0)
        print("\naverage over unseen people: "
              + ", ".join(f"{c} {100 * r:.0f}%" for c, r in zip(classes, mean)))

    if not args.no_save:
        model = fit(X, y, len(classes), args.width, args.epochs, args.seed, args.pool)
        print("\ntrained on everyone")
        save_model(model, args, classes, OUT / f"gesture_{args.width}.pt")


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--width", choices=list(WIDTHS), default="small")
    ap.add_argument("--pool", choices=list(POOLS), default="max", help="pooling over time (see model.py)")
    ap.add_argument("--epochs", type=int, default=30)
    ap.add_argument("--seed", type=int, default=0, help="training seed and which cues go to validation")
    ap.add_argument("--with-jump", action="store_true", help="jump as a 7th class")
    ap.add_argument("--lopo", action="store_true", help="leave one person out instead of the 80/20 split")
    ap.add_argument("--refit-all", action="store_true",
                    help="after the 80/20 report, save a model trained on 100%% of the data")
    ap.add_argument("--no-save", action="store_true", help="only print the results (plots are still saved)")
    args = ap.parse_args()

    classes = class_list(args.with_jump)
    X, y, person, session, cue, start = load_all(args.with_jump, return_start=True)
    print(f"{len(X)} windows from {', '.join(sorted(set(person)))}, classes: {', '.join(classes)}")
    print(f"model '{args.width}', {args.pool} pooling: "
          f"{count_parameters(GestureNet(len(classes), args.width, args.pool))} parameters")

    if args.lopo:
        run_lopo(args, classes, X, y, person)
    else:
        run_split(args, classes, X, y, person, session, cue, start)


if __name__ == "__main__":
    main()
