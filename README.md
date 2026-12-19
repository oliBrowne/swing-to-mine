<p align="center">
  <img src="docs/img/swing-to-mine.png" width="100%" alt="Swing to Mine • STM32F4 Discovery motion controller in a Minecraft landscape">
</p>

https://github.com/user-attachments/assets/fe6671e9-0975-4596-a5d7-a36f261bc5aa

<p align="center">
  <a href="https://raw.githubusercontent.com/oliBrowne/swing-to-mine/main/swing-to-mine.mp4"><strong>Direct MP4 (1:20)</strong></a> · STM32 controller and Minecraft gameplay side by side
</p>

<p align="center">
  <a href="docs/hardware.md"><img src="https://img.shields.io/badge/STM32F407VG-168_MHz-1966ae?style=flat-square" alt="STM32F407VG at 168 MHz"></a>
  <a href="docs/wiring.md"><img src="https://img.shields.io/badge/MPU--6050-100_Hz-23794e?style=flat-square" alt="MPU-6050 at 100 Hz"></a>
  <a href="training/export.py"><img src="https://img.shields.io/badge/ExecuTorch-int8-7961ba?style=flat-square" alt="ExecuTorch int8"></a>
  <a href="firmware/swing_to_mine/src/hid_out.c"><img src="https://img.shields.io/badge/USB-HID-c27122?style=flat-square" alt="USB HID"></a>
</p>

**Swing once to attack. Keep chopping to mine.** Both use the same mouse button in Minecraft Java Edition. We built a handheld controller that reads your motion and decides whether to click, hold, or release.

An STM32F4 Discovery board samples a six-axis motion sensor and runs a 6,774-parameter neural network on its Cortex-M4. Turn the board to aim and tilt it to walk. The PC sees a standard USB keyboard and mouse.

**Oliver Browne & Eli Garcia** · CU Boulder · Embedded AI · Fall 2026

[Build the controller](firmware/swing_to_mine/README.md#build) · [Train the model](training/README.md) · [See the results](docs/results.md) · [Try the tests](#try-it-without-a-board)

## Benchmarks

| Result | Test |
|---|---|
| **3.41 ms** | One int8 inference on the STM32F407 at 168 MHz, timed with the hardware cycle counter. [Board benchmark](docs/results.md#max-pooling-instead-of-average-nov-13-afternoon) |
| **97.5%** | Accuracy on one-second motion windows from people excluded from training, evaluated on a PC. [Per-person results](docs/results.md#each-person-tested-on-their-own-nov-23-on-the-pc) |
| **95.4%** | Share of 1,034 cued gestures that triggered the intended action during PC replay. It also fired **0.13 unintended actions per minute** between cues. [Replay method](training/per_person.py) |

We [recorded 1,439 labeled intervals](docs/results.md#final-presentation) from eight people, including periods of stillness. For the November 23 test, we held out one player at a time and averaged five training runs. Seven people had enough data for testing. The eighth contributed training data only.

We [tested the STM32 with Minecraft](https://github.com/oliBrowne/swing-to-mine/commit/c8550003bf0125060ba7f20f59d6a8320bb53595). The figures above come from separate benchmarks. We haven't published motion-to-click latency or accuracy for live gameplay.

## How a swing becomes a click

| <img src="docs/img/icon-sword.svg" alt="" width="32"><br>Attack | <img src="docs/img/icon-pick.svg" alt="" width="32"><br>Mine | <img src="docs/img/icon-block.svg" alt="" width="32"><br>Place | <img src="docs/img/icon-swap.svg" alt="" width="32"><br>Swap |
|:---:|:---:|:---:|:---:|
| Swing | Chop | Jab | Flick |
| Click | Hold | Right click | Scroll |

1. **Capture motion.** The accelerometer and gyroscope each supply three axes at 100 Hz. The firmware keeps the latest second of samples.
2. **Recognize a gesture.** Every 50 ms, an int8 convolutional network runs on the Cortex-M4 using ExecuTorch and CMSIS-NN. It predicts one of [five gestures or no action](training/labels.py).
3. **Decide when to act.** A gesture must win three consecutive predictions with at least 60% confidence each before it can trigger an action.

The [control scheme](docs/controls.md) separates aiming, walking, and inventory selection. Tilting to walk and flicking up to jump use simple rules in move mode. The network handles gestures in look mode.

### Clicks and holds

One swing appears in several overlapping windows. The [decoder](firmware/swing_to_mine/src/gesture_decoder.c) blocks a second click until another class wins three predictions in a row. Mining gets a different rule. It keeps the button down through short pauses between chops and releases it after more than 400 ms without a mining prediction.

[`firmware/swing_to_mine/src/gesture_decoder.h`](firmware/swing_to_mine/src/gesture_decoder.h)

```c
#define DEC_MIN_PROB        0.60f
#define DEC_AGREE_RUNS      3
#define DEC_COOLDOWN_MS     300
#define DEC_REARM_RUNS      3
#define DEC_MINE_RELEASE_MS 400
```

## Design decisions

**Keeping the cursor steady.** Pressing the button can move the hand enough to miss an inventory slot. The [controller](firmware/swing_to_mine/src/controller.c) freezes the pointer while the button is down and clicks on release. It also disables the automatic rest pause in inventory mode so careful aiming doesn't swallow a click.

**Finding the bottleneck.** In an early int8 build, about 70% of debugger samples landed in `memcpy`. A compiler flag forced a function call for each four-byte read. [Changing the build flags](firmware/model_test/README.md#things-that-took-a-while-to-find) let the Cortex-M4 load those bytes directly, bringing inference from roughly 21 ms to 3.43 ms. Switching to max pooling gave the 3.41 ms result above.

**What helped most.** Recording more players taught us more than making the network bigger. For example, after we [added one player’s recordings](docs/results.md#fourth-person-p11-nov-14-night-on-the-pc), accuracy on another player’s block placement windows rose from 89% to 99%. It still missed their slow sword swings.

**Choosing the model size.** At 3.41 ms per inference, the full model uses about 7% of the 50 ms between predictions. In a [separate compression study](docs/compression-and-speed.md), training a smaller network from scratch worked at least as well as pruning it to the same size. We kept the full model because it already fit the timing budget.

**Where it struggles.** Slow sword swings can look like idle time, and aiming can look like a jab that places a block. In the [recorded tests](docs/results.md#each-person-tested-on-their-own-nov-23-on-the-pc), one person's slow sword swings triggered the intended action only 70% of the time. A useful next test is to measure false clicks during sustained aiming across more players.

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

<sub>Independent student project. Minecraft is a trademark of Mojang Synergies AB. Not affiliated with Mojang or Microsoft. The banner is an illustration of the controller concept.</sub>
