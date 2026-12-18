"""Check the 2022.01 SSM4 EU V28.6.0 installer inventory offline."""

import argparse
import hashlib
import shutil
import struct
import tempfile
import zlib
from collections import defaultdict
from pathlib import Path
from typing import NamedTuple
from zipfile import BadZipFile, ZipFile

INSTALLER_SHA256 = "683e0fcca164ca923c1982a2da1234e4005bdfa3ab31f21475da4cad57185cda"
HEADER_OFFSET = 4052136
HEADER_SIZE = 1265184
DIRECTORY_TABLE = 23557
FILE_TABLE = DIRECTORY_TABLE + 3664
FILE_COUNT = 0x3149
FILE_RECORD_SIZE = 87
PAYLOAD_OFFSET = 5317408
REGIONS = ("AP", "CSA", "EU", "JP", "ME", "NA")


class Entry(NamedTuple):
  directory: str
  name: str
  size: int
  packed_size: int
  offset: int
  flags: int


def read_name(header, offset):
  start = DIRECTORY_TABLE + offset
  return header[start:start + 500].decode("utf-16le", "ignore").split("\0", 1)[0]


def read_entries(installer):
  installer.seek(HEADER_OFFSET)
  header = installer.read(HEADER_SIZE)
  entries = []
  for index in range(FILE_COUNT):
    record = FILE_TABLE + index * FILE_RECORD_SIZE
    flags, size, packed_size, offset = struct.unpack_from("<HQQQ", header, record)
    name_offset, directory_index = struct.unpack_from("<IH", header, record + 58)
    directory_offset, = struct.unpack_from("<I", header, DIRECTORY_TABLE + 4 * directory_index)
    entries.append(Entry(read_name(header, directory_offset), read_name(header, name_offset), size, packed_size, offset, flags))
  return entries


def read_member(installer, entry):
  # Unpack the installer wrapper. The DTM and VehicleSystem members stay opaque.
  installer.seek(PAYLOAD_OFFSET + entry.offset)
  packed = installer.read(entry.packed_size)
  if entry.flags == 0:
    data = packed
  elif entry.flags == 4:
    data = bytearray()
    cursor = 0
    while cursor < len(packed):
      length, = struct.unpack_from("<H", packed, cursor)
      cursor += 2
      data.extend(zlib.decompress(packed[cursor:cursor + length], -15))
      cursor += length
    if cursor != len(packed):
      raise ValueError(f"Invalid compressed block size for {entry.name}")
  else:
    raise ValueError(f"Unsupported installer flags for {entry.name}: {entry.flags:#x}")
  if len(data) != entry.size:
    raise ValueError(f"Unexpected member length for {entry.name}")
  return bytes(data)


def check_regions(installer, entries):
  dtm = defaultdict(dict)
  systems = {}
  directories = {f"SUBARU\\{region}\\DB": region for region in REGIONS}
  for entry in entries:
    if entry.directory not in directories:
      continue
    region = directories[entry.directory]
    if entry.name.endswith("_DTM.xml"):
      dtm[region][entry.name] = hashlib.sha256(read_member(installer, entry)).hexdigest()
    elif entry.name == "VehicleSystem.xml":
      systems[region] = (entry.size, hashlib.sha256(read_member(installer, entry)).hexdigest())

  north_america = dtm["NA"]
  if len(north_america) != 90 or any(dtm[region] != north_america for region in REGIONS):
    raise ValueError("Unexpected regional DTM counts or content")
  if len(systems) != len(REGIONS) or len({digest for _, digest in systems.values()}) != len(REGIONS):
    raise ValueError("Unexpected regional VehicleSystem content")

  print(f"{len(north_america)} DTM members per region with identical names and content across {', '.join(REGIONS)}")
  for region in REGIONS:
    size, digest = systems[region]
    print(f"{region} VehicleSystem.xml  {size} bytes  SHA-256 {digest}")


def check_english_labels(installer, entry):
  expected_name = "sZBWoDdHEhGgp_.mLW"
  if entry.name != expected_name:
    raise ValueError("Unexpected English resource name")
  data = read_member(installer, entry)
  table_size, = struct.unpack_from(">I", data, 4)
  if table_size != 100151 * 4:
    raise ValueError("Unexpected English string index length")
  print(f"English resource {entry.name}  record 1185  {table_size // 4} index slots")

  for index, expected_offset, port in ((61697, 989411, 14), (61698, 989481, 16)):
    relative_offset, = struct.unpack_from(">I", data, 8 + index * 4)
    offset = 9 + table_size + relative_offset
    label = f"Cruise Control SW Voltage (Port{port})"
    encoded = (label + "\0").encode("utf-16le")
    count = data.count(encoded)
    if offset != expected_offset or data[offset:offset + len(encoded)] != encoded or count != 1:
      raise ValueError(f"Unexpected English string location or count for Port{port}")
    print(f"{label}  localization index {index}  byte offset {offset}  occurrences {count}")


def check_installer(installer):
  digest = hashlib.file_digest(installer, "sha256").hexdigest()
  if digest != INSTALLER_SHA256:
    raise ValueError(f"Unknown installer SHA-256 {digest}")
  entries = read_entries(installer)
  print(f"SSM4 EU V28.6.0  SHA-256 {digest}")
  check_regions(installer, entries)
  check_english_labels(installer, entries[1185])


def check(path):
  if path.suffix.lower() != ".zip":
    with path.open("rb") as installer:
      check_installer(installer)
    return
  with ZipFile(path) as archive, tempfile.TemporaryFile() as inner:
    nested = [n for n in archive.namelist() if n.endswith("-3-001.zip")]
    if len(nested) != 1:
      raise ValueError("Expected the 2022.01 outer archive ending -1-003.zip")
    with archive.open(nested[0]) as src:
      shutil.copyfileobj(src, inner, 1024 * 1024)
    with ZipFile(inner) as package, tempfile.TemporaryFile() as installer:
      with package.open("2022.01/SSM4/SSM4_EU_V28.6.0.exe") as src:
        shutil.copyfileobj(src, installer, 1024 * 1024)
      installer.seek(0)
      check_installer(installer)


if __name__ == "__main__":
  parser = argparse.ArgumentParser(description=__doc__)
  parser.add_argument("installer", type=Path, help="2022.01 SSM4_EU_V28.6.0.exe or outer archive ending -1-003.zip")
  try:
    check(parser.parse_args().installer)
  except (OSError, ValueError, struct.error, zlib.error, BadZipFile, KeyError) as error:
    parser.exit(1, f"{error}\n")
