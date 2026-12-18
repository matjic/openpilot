"""Read-only structural comparison of the four local pass2 pseudocode exports."""
import argparse
import re
from pathlib import Path

BUILDS = ("XE1R201a00G", "XE1R201k00G", "XE1R201z00G", "XE1R202G00G")
# Starting lines in the existing Ghidra exports. Names are behavioral interpretations.
ROUTINES = {
  "cancel candidate": (61506, 61702, 62085, 60427),
  "retained-target resume": (63528, 63724, 64107, 62419),
  "active increase": (63963, 64159, 64542, 62841),
  "adjustment eligibility": (64092, 64288, 64671, 62970),
  "downstream engagement": (63779, 63975, 64358, 62670),
}


def normalized(lines, start):
  if not lines[start - 1].startswith("void FUN_"):
    raise ValueError(f"Expected function at line {start}. Check export version.")
  body = "\n".join(lines[start - 1:lines.index("}", start) + 1])
  names = {}

  def rename(match):
    # Preserve repeated references and type prefixes even when RAM labels differ.
    prefix, address = match.groups()
    return prefix + str(names.setdefault((prefix, address), len(names)))

  return re.sub(r"(Ram|LAB_|FUN_)([0-9a-f]{8})", rename, body)


def compare(root):
  exports = [(root / build / "decompiled.c").read_text().splitlines() for build in BUILDS]
  for name, starts in ROUTINES.items():
    signatures = {}
    for lines, start in zip(exports, starts, strict=True):
      body = normalized(lines, start)
      signatures.setdefault(body, []).append(start)
    print(name, list(signatures.values()))


if __name__ == "__main__":
  parser = argparse.ArgumentParser(description=__doc__)
  parser.add_argument("root", type=Path, nargs="?", default=Path.home() / "subaru/ROM-decompilations/pass2")
  compare(parser.parse_args().root)
