"""Check known SSM3 2022.01 comparison records offline. No DLL loading or vehicle access."""
import argparse
import csv
import hashlib
import shutil
import struct
import tempfile
from pathlib import Path
from zipfile import ZipFile


def check(archive):
  prefix = "2022.01/SSM3/"
  desktop = archive.read(prefix + "Select Monitor/Database/DBFUK010.dll")
  companion = archive.read(prefix + "Cfap/DBFUK010.sdb")
  locale = archive.read(prefix + "Select Monitor/Locale/ENU.csv")
  for name, data, digest in (
    ("DBFUK010.dll", desktop, "70477caa45cdf707fb5a2287e69121b9b8632707d363d0135856db3bf0d2888b"),
    ("DBFUK010.sdb", companion, "c1cad818b8b168e04230b89677ff59baaf8730759a4719180938e42746907cbf"),
    ("ENU.csv", locale, "a0f5938caf729a7c55eb2240a49697f8d4af7addc7a5b603e2b6bf29f08576f8"),
  ):
    if hashlib.sha256(data).hexdigest() != digest:
      raise ValueError(f"Unknown SSM3 file revision: {name}")
  rows = csv.reader(locale.decode("latin1").splitlines())
  labels = {int(row[0]): row[3] for row in rows if len(row) > 3 and row[0].isdigit()}

  # Offsets of the label in the DLL and the two-byte item in the SDB respectively.
  for a, b in ((0x12488, 0x10590), (0x2a548, 0x1064c), (0x2a608, 0x10708), (0x2a6c8, 0x2b9c8), (0x2a788, 0x2ba84)):
    label = labels[struct.unpack_from("<I", desktop, a)[0]]
    item = desktop[a - 80:a - 78]
    scale = struct.unpack_from("<d", desktop, a + 8)[0]
    unit = struct.unpack_from("<I", desktop, a + 40)[0]
    bounds = struct.unpack_from("<dd", desktop, a + 64)
    if (item != companion[b:b + 2] or desktop[a - 104:a - 100][::-1] != companion[b - 24:b - 20] or
        scale != struct.unpack_from(">d", companion, b + 88)[0] or bounds != struct.unpack_from(">dd", companion, b + 140)):
      raise ValueError(f"Record mismatch at {a:#x}")
    print(f"{label}  item 0x{item.hex()}  scale {scale:g}", f"{labels[unit]}  range {bounds}" if unit else "")


def main(path):
  with ZipFile(path) as archive:
    nested = [n for n in archive.namelist() if n.endswith("-3-001.zip")]
    if not nested:
      check(archive)
      return
    with archive.open(nested[0]) as src, tempfile.TemporaryFile() as tmp:
      shutil.copyfileobj(src, tmp, 1024 * 1024)
      with ZipFile(tmp) as inner:
        check(inner)


if __name__ == "__main__":
  parser = argparse.ArgumentParser(description=__doc__)
  parser.add_argument("archive", type=Path, help="2022.01 outer archive ending -1-003.zip or its inner -3-001.zip")
  main(parser.parse_args().archive)
