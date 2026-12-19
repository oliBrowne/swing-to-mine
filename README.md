<p align="center">
  <img src="docs/img/banner.svg" width="100%" alt="Swing to Mine • Embedded motion controller for Minecraft">
</p>

<p align="center">
  <strong>Oliver Browne &amp; Eli Garcia</strong> · CU Boulder · Embedded AI · Fall 2026
</p>

Swing once to attack. Keep chopping to mine. Both actions use the same mouse button in Minecraft, so the controller has to decide when to click, when to hold, and when to let go.

We built **Swing to Mine** around an STM32F4 Discovery board and an MPU-6050 motion sensor. A 6,774-parameter neural network recognizes gestures on the microcontroller. The board sends standard USB keyboard and mouse inputs to Minecraft Java Edition.

[Controller firmware](firmware/swing_to_mine/README.md) · [Model and training](training/README.md) · [Test results](docs/results.md) · [Wiring](docs/wiring.md)

## What we measured

| Result | Test |
|---|---|
| **3.41 ms** per inference | Timed the int8 model on the STM32F407 at 168 MHz using its cycle counter. This measures one model pass. [Board benchmark](docs/results.md#max-pooling-instead-of-average-nov-13-afternoon) |
| **97.5%** window accuracy | Classified one-second motion windows on a PC. Each test participant was excluded from training. [Per-person results](docs/results.md#each-person-tested-on-their-own-nov-23-on-the-pc) |
| **95.4%** of gestures detected | Replayed continuous recordings on a PC and counted how often the decoder fired the intended action across 1,034 cues. It also fired **0.13 unintended actions per minute** between cues. [Replay method](training/per_person.py) |

We collected motion data from eight people. Seven had enough data to test individually, and the eighth contributed training data only. The November 23 evaluation averaged five training runs. Window accuracy gives each person equal weight, while the replay rate pools cues across people.

We [tested the STM32 with Minecraft](https://github.com/oliBrowne/swing-to-mine/commit/c8afa4f86fda52bd8dc60da3eb64c15dfc714f81). The figures above come from separate benchmarks. We haven't published motion-to-click latency or accuracy for live gameplay.

## How a swing becomes a click

1. **Capture motion.** The accelerometer and gyroscope each supply three axes at 100 Hz. The firmware keeps the latest second of samples.
2. **Recognize a gesture.** Every 50 ms, an int8 convolutional network runs on the Cortex-M4 using ExecuTorch and CMSIS-NN. It predicts one of [five gestures or no action](training/labels.py).
3. **Decide when to act.** The [gesture decoder](firmware/swing_to_mine/src/gesture_decoder.c) waits for three consecutive predictions with at least 60% confidence. It suppresses repeat clicks while the same swing is still in the window.

| Motion | Controller response |
|---|---|
| <img src="docs/img/icon-sword.svg" alt="" width="24"> Sideways swing | Click once to attack |
| <img src="docs/img/icon-pick.svg" alt="" width="24"> Repeated chopping | Hold the button to mine, then release when chopping stops |
| <img src="docs/img/icon-block.svg" alt="" width="24"> Forward jab | Right-click to place a block |
| <img src="docs/img/icon-swap.svg" alt="" width="24"> Left or right flick | Scroll one inventory slot |

The [control scheme](docs/controls.md) separates aiming, walking, and inventory selection. Tilting to walk and flicking up to jump use simple rules in move mode. The network handles gestures in look mode.

## Design decisions

**Keeping the cursor steady.** Pressing the button can move the hand enough to miss an inventory slot. The [controller](firmware/swing_to_mine/src/controller.c) freezes the pointer while the button is down and clicks on release. It also disables the automatic rest pause in inventory mode so careful aiming doesn't swallow a click.

**Finding the bottleneck.** In an early int8 build, about 70% of debugger samples landed in `memcpy`. A compiler flag forced a function call for each four-byte read. [Changing the build flags](firmware/model_test/README.md#things-that-took-a-while-to-find) let the Cortex-M4 load those bytes directly, bringing inference from roughly 21 ms to 3.43 ms. Switching to max pooling gave the 3.41 ms result above.

**Choosing the model size.** At 3.41 ms per inference, the full model uses about 7% of the 50 ms between predictions. In a [separate compression study](docs/compression-and-speed.md), training a smaller network from scratch worked at least as well as pruning it to the same size. We kept the full model because it already fit the timing budget.

**Where it struggles.** Slow aiming can resemble a forward jab and place a block by mistake. In the [recorded tests](docs/results.md#each-person-tested-on-their-own-nov-23-on-the-pc), one person's slow sword swings triggered the intended action only 70% of the time. A useful next test is to measure false clicks during sustained aiming across more players.

## Try it without a board

From the repository root on Linux, with Make, a C compiler with sanitizer support, Python 3, and NumPy installed, run the controller checks and compare the C decoder against the Python reference.

```bash
make -C firmware/swing_to_mine/test
make -C firmware/swing_to_mine/test parity
```

To explore the [recorded dataset](data/README.md) and evaluate the model, run these commands in a Python virtual environment.

```bash
python -m pip install -r training/requirements.txt
python training/dataset.py
python training/per_person.py
```

The dataset includes additional recordings since the November 23 benchmark. See the [experiment log](docs/results.md) for the data revision and evaluation settings.

## Build the controller

1. [Wire the sensor](docs/wiring.md) and [initialize the firmware dependencies](firmware/swing_to_mine/README.md#build).
2. [Train and export the model](training/README.md) or use the default build to try the controls without gesture recognition.
3. [Build with `SWING_MODEL=ON`](firmware/swing_to_mine/README.md#build) to enable gestures, then [check the board](firmware/swing_to_mine/README.md#first-test-on-the-board).

To collect new data, use the [capture firmware](firmware/capture/README.md) and [serial recorder](host/README.md). The [standalone benchmark](firmware/model_test/README.md) measures inference time without the USB or sensor loop.

---

<sub>Independent student project. Minecraft is a trademark of Mojang Synergies AB. Not affiliated with Mojang or Microsoft. All pixel art in this repository is original.</sub>
