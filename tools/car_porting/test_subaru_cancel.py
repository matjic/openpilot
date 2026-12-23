"""Offline Gen 2 Outback cancellation replay. Times are microseconds relative to the first sendcan."""
import unittest

from opendbc.car import Bus, gen_empty_fingerprint, structs
from opendbc.car.subaru.interface import CarInterface
from opendbc.car.subaru.values import CAR, SubaruSafetyFlags


def replay(stock, ticks, *, swipe_enabled):
  """Feed recorded bus 1 samples through the real parser and controller. No CAN device required."""
  fp = gen_empty_fingerprint()
  fp[1][0x146] = 8
  model = CAR.SUBARU_OUTBACK
  cp = CarInterface.get_params(model, fp, [], False, False, False)
  if not swipe_enabled:
    cp.safetyConfigs[0].safetyParam &= ~int(SubaruSafetyFlags.OUTBACK_SWIPE)
  sp = CarInterface.get_params_sp(cp, model, fp, [], False, False, False)
  ci = CarInterface(cp, sp)
  ci.CS.update(ci.can_parsers)
  cc = structs.CarControl()
  samples = iter(stock)
  sample = next(samples, None)
  for t, cancel in ticks:
    while sample and sample[0] <= t:
      ts, payload = sample
      ci.can_parsers[Bus.alt].update([(10**9 + ts * 1000, [(0x221, bytes.fromhex(payload), 1)])])
      sample = next(samples, None)
    ci.CS.out, _ = ci.CS.update(ci.can_parsers)
    cc.cruiseControl.cancel = cancel
    _, frames = ci.apply(cc.as_reader(), structs.CarControlSP(), 10**9 + t * 1000)
    yield [data.hex() for addr, data, bus in frames if addr == 0x221 and bus == 1]


def filter_repeats(times, frames):
  """Offline comparison only. An idle tick ends the request even if stock data is unchanged."""
  previous = None
  for t, tick in zip(times, frames, strict=True):
    if not tick:
      previous = None
      continue
    payload, = tick
    counter = bytes.fromhex(payload)[1] & 15
    if counter != previous:
      yield t, counter
    previous = counter


class TestSubaruCancel(unittest.TestCase):
  def check_window(self, stock, times, expected, acc_off, before):
    # Characterize current timing. Holding the recorded ACC transition fixed is
    # useful for counting opportunities only, never for predicting ECU response.
    ticks = [(t, True) for t in times]
    # The recorded windows predate swipe activation. Preserve those exact fixtures.
    frames = list(replay(stock, ticks, swipe_enabled=False))
    self.assertEqual(frames, [[payload] for payload in expected])
    retained = list(filter_repeats(times, frames))
    self.assertEqual([t for t, _ in retained if t < acc_off], before)
    self.assertEqual(len(retained), 2)
    for t, counter in retained:
      following = next(payload for ts, payload in stock if ts > t)
      self.assertEqual(bytes.fromhex(following)[1] & 15, counter)

    # The production sender advances the host counter even between two stock samples.
    # Check every byte against the historical frame with its counter and checksum adjusted.
    live = list(replay(stock, ticks, swipe_enabled=True))
    first = bytes.fromhex(expected[0])[1] & 15
    for i, payload in enumerate(expected):
      data = bytearray.fromhex(payload)
      counter = (first + i) % 16
      data[0] = (data[0] + counter - (data[1] & 15)) % 256
      data[1] = (data[1] & 0xf0) | counter
      self.assertEqual(live[i], [data.hex()])

  def test_dec20(self):
    stock = [(-52038, "1f1f282393ff0000"), (-2388, "1410282397ff0000"),
             (47871, "1511282397ff0000"), (97588, "0512282386ff0000")]
    self.check_window(stock, [0, 10576, 20012, 30422, 39907, 50666],
                      ["0c111a2797ff0001"] * 5 + ["0d121a2797ff0001"], 47871, [0])

  def test_dec16(self):
    stock = [(-83003, "1113282391ff0000"), (-33073, "1214282391ff0000"),
             (16482, "1715282395ff0000"), (66997, "0716282384ff0000")]
    self.check_window(stock, [0, 9711, 19455, 30214, 39906, 49536],
                      ["0a151a2791ff0001"] * 2 + ["0f161a2795ff0001"] * 4, 46723, [0, 19455])

  def test_wrap_release_and_repress_with_delayed_stock(self):
    stock = [(-1000, "1f1f282393ff0000"), (90000, "1410282397ff0000")]
    ticks = [(t, t != 10000) for t in range(0, 100000, 10000)]
    live = list(replay(stock, ticks, swipe_enabled=True))
    self.assertEqual([[bytes.fromhex(d)[1] & 15 for d in tick] for tick in live], [[0], []] + [[i] for i in range(1, 9)])
    frames = list(replay(stock, ticks, swipe_enabled=False))
    self.assertEqual([[bytes.fromhex(d)[1] & 15 for d in tick] for tick in frames], [[0], []] + [[0]] * 7 + [[1]])
    self.assertEqual(list(filter_repeats([t for t, _ in ticks], frames)), [(0, 0), (20000, 0), (90000, 1)])
