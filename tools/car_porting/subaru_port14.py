"""Screen recorded Outback CAN for a shared switch voltage using Main as the reference."""
import argparse
from pathlib import Path

import numpy as np

from tools.car_porting.subaru_acc import segments
from tools.car_porting.subaru_lkas_pulses import decode, frames_for_route


def sample_windows(t, x, targets):
  i = t.searchsorted(targets).clip(1, len(t) - 1)
  i -= np.abs(t[i - 1] - targets) < np.abs(t[i] - targets)
  return x[i], (np.abs(t[i] - targets) <= 60).all(axis=0)


def windows(frames):
  t, x = decode(frames[1, 0x146, 8])
  main = (x[:, 5] >> 2) & 1
  edges = np.flatnonzero(main[1:] != main[:-1]) + 1
  # Only use complete Main pulses wholly inside this route.
  start, end = edges[:-1], edges[1:]
  rising, falling = t[start[main[start] == 1]], t[end[main[start] == 1]]
  if not len(rising):
    raise ValueError("No complete Main pulses")
  delays = np.arange(-100, 101, 20)
  targets = np.array([rising - 250, (rising + falling) / 2, falling + 250])[:, None, :] + delays[None, :, None]
  result = {}
  for k, rows in frames.items():
    if len(rows) < 3 or not k[2]:
      continue
    y, valid = sample_windows(*decode(rows), targets)
    if valid.sum(axis=1).max() >= 0.75 * len(rising):
      result[k] = y, valid
  print(len(rising), "complete Main pulses,", len(result), "eligible streams")
  t, x = decode(frames[2, 0x322, 8])
  off = ((x[:, 2] >> 2) & 3) == 0
  edges = t[1:][off[1:] != off[:-1]]
  delta = edges[:, None] - rising
  edges = edges[~np.any((delta >= 0) & (delta <= 100), axis=1)]
  # Keep samples around the HUD changes separate from Main screening.
  for k in result:
    t, x = decode(frames[k])
    # Include every frame in the closed interval, even between 20 ms grid points.
    first = t.searchsorted(edges - 200)
    stop = t.searchsorted(edges + 100, side="right")
    indices = first[:, None] + np.arange((stop - first).max(initial=0))
    valid = indices < stop[:, None]
    result[k] += (x[np.where(valid, indices, 0)], valid)
  return result


def fields(nbytes):
  # Report physical bits in increasing significance, LSB0 within each byte.
  for reverse in (False, True):
    order = np.arange(nbytes * 8).reshape(-1, 8)
    if reverse:
      order = order[::-1]
    bits = order.ravel()
    for width in range(2, min(len(bits), 16) + 1):
      idx = np.lib.stride_tricks.sliding_window_view(bits, width)
      if reverse:
        idx = idx[idx[:, 0] // 8 != idx[:, -1] // 8]
      yield idx


def screen(a, b):
  tested = 0
  hits = {}
  for key in sorted(a.keys() & b.keys()):
    y = np.concatenate([a[key][0], b[key][0]], axis=2)
    mask = np.concatenate([a[key][1], b[key][1]], axis=1)
    split = a[key][1].shape[1]
    bits = np.unpackbits(y, axis=-1, bitorder="little").astype(np.int32)
    for idx in fields(key[2]):
      tested += len(idx)
      # A scalar voltage should move away from both idle samples in the same direction.
      pre, mid, post = bits[..., idx] @ (1 << np.arange(idx.shape[1], dtype=np.int32))
      for direction in (1, -1):
        good = mask[:, :, None] & ((mid - pre) * direction > 0) & ((mid - post) * direction > 0)
        matched = (good[:, :split].mean(axis=1) >= 0.75) & (good[:, split:].mean(axis=1) >= 0.75)
        for j in np.flatnonzero(matched.any(axis=0)):
          scores = good[:, :, j].sum(axis=1)
          delay = np.argmax(np.where(matched[:, j], scores, -1))
          idle = np.median(np.r_[pre[delay, :, j], post[delay, :, j]][np.tile(mask[delay], 2)])
          held = np.median(mid[delay, mask[delay], j])
          intermediate = []
          for source in (a, b):
            samples, valid = source[key][2:]
            values = np.unpackbits(samples, axis=-1, bitorder="little")[..., idx[j]] @ (1 << np.arange(idx.shape[1]))
            if held == idle:
              intermediate.append(0)
              continue
            ratio = (values - idle) / (held - idle)
            intermediate.append(int(np.sum(np.any(valid & (ratio >= 0.2) & (ratio <= 0.8), axis=1))))
          hits[key, tuple(map(int, idx[j])), direction] = tuple(intermediate)
  return tested, hits


def report(a, b):
  tested, hits = screen(a, b)
  print(tested, "fields,", len(hits), "field and polarity matches")
  for key in sorted({k for k, _, _ in hits}):
    group = [set(bits) for k, bits, _ in hits if k == key]
    best = max((v for (k, _, _), v in hits.items() if k == key), key=sum)
    print(key[0], hex(key[1]), key[2], len(group), "matches, shared bits", sorted(set.intersection(*group)), "best intermediate coverage", best)


if __name__ == "__main__":
  parser = argparse.ArgumentParser(description=__doc__)
  parser.add_argument("root", type=Path)
  root = parser.parse_args().root
  report(*(windows(frames_for_route(segments(root.glob(route + "--*")))) for route in ("00000000--14a0789a18", "00000001--d02f5932ef")))
