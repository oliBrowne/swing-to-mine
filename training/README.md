# Gesture recognition

The model takes one second of accelerometer and gyroscope data (six channels, 100 samples each). A small convolutional network predicts [five gestures or no action](labels.py). The [stream evaluator](evaluate_stream.py) turns repeated predictions into clicks, holds, and scrolls using the same rules as the [firmware decoder](../firmware/swing_to_mine/src/gesture_decoder.c).

## Run an experiment

From the repository root, activate a Python virtual environment, then install the dependencies and check how many windows each participant contributed.

```bash
python -m pip install -r training/requirements.txt
python training/dataset.py
```

| Question | Command |
|---|---|
| How well does the model handle new cues from familiar people? | `python training/train.py` |
| How well does it handle a new person? | `python training/train.py --lopo` |
| What happens between gestures? | `python training/evaluate_stream.py` |
| How consistent are the results across people and training seeds? | `python training/per_person.py` |

## Reading the results

**New cues.** The default [training script](train.py) groups windows by cue and background by 20-second block, then holds out roughly 20% for validation. People can appear on both sides. The [November 29 run](../docs/results.md#8020-split-with-look-around-idle-from-p01-nov-29-on-the-pc) classified 99.2% of 2,656 validation windows correctly.

**New people.** [Per-person evaluation](per_person.py) excludes one person's entire recording history from training, then scores individual windows and replays their sessions every 50 ms. Participants with fewer than 200 windows contribute only to training. The [November 23 benchmark](../docs/results.md#each-person-tested-on-their-own-nov-23-on-the-pc) used seven test participants, five seeds and the [recordings at 083b901](https://github.com/oliBrowne/swing-to-mine/tree/083b901a0848c47a598b0a6172a83188e2567143/data/raw). Additional aiming sessions have since been added.

**Continuous use.** A correct action during a cue counts as a hit even if an extra action also fires. Check the wrong-action counts and false triggers per minute alongside the hit rate. For example, a player can swing the sword correctly and still trigger an unwanted inventory scroll.

## From recordings to the board

1. [Load the sessions](dataset.py). Align cues to motion peaks, exclude flagged recording errors, and extract one-second windows. [Recording format and consent rules](../data/README.md).
2. [Train the network](train.py). Augmentation varies motion strength, sensor noise and orientation. The default [GestureNet](model.py) has 6,774 parameters and uses max pooling over time.
3. [Export to ExecuTorch](export.py). The exporter folds batch normalization into the convolutions and maps the temporal filters to CMSIS-NN kernels for int8 execution on the Cortex-M4.
4. [Benchmark on the board](../firmware/model_test/README.md) or [build the controller](../firmware/swing_to_mine/README.md#build) with the exported model.

Use the [ExecuTorch environment](../firmware/swing_to_mine/README.md#build) for export. Install the training requirements in that environment with a compatible PyTorch version. The following commands report the validation split, retrain on all recordings, and write `training/out/model_test/model.pte`.

```bash
python training/train.py --refit-all
python training/export.py
```

## Model size and speed

[Compression experiments](../docs/compression-and-speed.md) compare channel pruning with training narrower models from scratch. Run `python training/prune.py` in the ExecuTorch environment for the sweep. The [full model's 3.41 ms inference time](../docs/results.md#max-pooling-instead-of-average-nov-13-afternoon) was measured on hardware. Timings for the smaller models are simulator estimates.
