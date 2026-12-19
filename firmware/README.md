# STM32F4 firmware

The STM32F4 Discovery board runs four separate firmware builds. Start with the [controller](swing_to_mine/README.md) for gameplay or the [benchmark](model_test/README.md) for inference timing.

| Build | Purpose |
|---|---|
| [Controller](swing_to_mine/README.md) | USB keyboard and mouse, gyro aiming, walking, inventory and optional on-device gesture recognition. Use `SWING_MODEL=ON` for gestures. |
| [Capture](capture/README.md) | Stream MPU-6050 samples at 100 Hz over UART to the [recording tool](../host/README.md). |
| [Model benchmark](model_test/README.md) | Time inference on recorded windows using the Cortex-M4 cycle counter. The [int8 model with max pooling](../docs/results.md#max-pooling-instead-of-average-nov-13-afternoon) took 3.41 ms per window at 168 MHz. |
| [Sensor and LED test](live_test/README.md) | Inspect predictions using the board LEDs without sending keyboard or mouse events. |

## Controller code

| Component | Source |
|---|---|
| Sampling, scheduling and model calls | [main.c](swing_to_mine/src/main.c) · [model_executorch.cpp](swing_to_mine/src/model_executorch.cpp) |
| Modes, button timing and sensitivity | [controller.c](swing_to_mine/src/controller.c) · [button.c](swing_to_mine/src/button.c) · [config.h](swing_to_mine/src/config.h) |
| Motion, aiming and walking | [motion.c](swing_to_mine/src/motion.c) · [air_mouse.c](swing_to_mine/src/air_mouse.c) · [tilt_walk.c](swing_to_mine/src/tilt_walk.c) |
| Gesture decisions and USB output | [gesture_decoder.c](swing_to_mine/src/gesture_decoder.c) · [hid_out.c](swing_to_mine/src/hid_out.c) |

## Getting started

- [Hardware](../docs/hardware.md) and [sensor wiring](../docs/wiring.md)
- [Build instructions](swing_to_mine/README.md#build) and [first board test](swing_to_mine/README.md#first-test-on-the-board)
- [Host tests, recorded data replay and Renode simulation](swing_to_mine/README.md#checks-without-hardware)
