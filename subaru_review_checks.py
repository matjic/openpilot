"""Offline observations at opendbc bce48b3. Run with PYTHONPATH=opendbc_repo. No CAN device access."""
from opendbc.can import CANParser, CANPacker
from opendbc.car import Bus, gen_empty_fingerprint, structs
from opendbc.car.fw_versions import match_fw_to_car, Ecu
from opendbc.car.subaru.fingerprints import FW_VERSIONS
from opendbc.car.subaru.interface import CarInterface, CAR
from opendbc.car.subaru.subarucan import create_preglobal_es_distance
from opendbc.car.subaru.values import DBC


def outback(command):
  fp = gen_empty_fingerprint()
  fp[2][0x323] = 8
  model = CAR.SUBARU_OUTBACK
  cp = CarInterface.get_params(model, fp, [], False, False, False)
  sp = CarInterface.get_params_sp(cp, model, fp, [], False, False, False)
  ci = CarInterface(cp, sp)
  # Initialize lazy parser subscriptions, then populate cached inputs directly.
  ci.CS.update(ci.can_parsers)
  cam = ci.can_parsers[Bus.cam].vl
  cam["ES_LKAS_State"].update(LKAS_Alert_Msg=6, LKAS_Alert=5)
  cam["ES_Infotainment"]["LKAS_State_Infotainment"] = 2
  alt = ci.can_parsers[Bus.alt].vl
  alt["ES_Distance"].update({"COUNTER": 4, command: 1})
  alt["CruiseControl"].update(Cruise_On=1, Cruise_Activated=1)
  pt = ci.can_parsers[Bus.pt].vl
  pt["BodyInfo"]["DOOR_OPEN_TRUNK"] = 1
  for gear in ([121, 137, 145, 153, 161, 169, 177] if command == "Cruise_Resume" else []):
    pt["Transmission"]["Gear"] = gear
    state, _ = ci.CS.update(ci.can_parsers)
    print("Gear", gear, state.gearShifter, "trunk only, doorOpen", state.doorOpen)
  pt["Transmission"]["Gear"] = 121
  ci.CS.out, _ = ci.CS.update(ci.can_parsers)
  cc = structs.CarControl()
  cc.hudControl.visualAlert = structs.CarControl.HUDControl.VisualAlert.steerRequired
  cc.cruiseControl.cancel = True
  cc.latActive = True
  dbc = DBC[model][Bus.pt]
  for tick in range(5):
    _, frames = ci.apply(cc.as_reader(), structs.CarControlSP())
    # Fresh decoder per tick to inspect even a repeated counter.
    parser = CANParser(dbc, [("ES_Distance", 20)], 1)
    parser.update([(10**9 + tick * 10**7, frames)])
    d = parser.vl["ES_Distance"]
    print("Cancel,", command, "counter", d["Cruise_Cancel"], d[command], d["COUNTER"])
    if tick == 0:
      hud = CANParser(dbc, [("ES_LKAS_State", 10), ("ES_Infotainment", 10)], 0)
      hud.update([(10**9, frames)])
      s = hud.vl["ES_LKAS_State"]
      print("Cluster, infotainment, audio, lateral-only dash", s["LKAS_Alert_Msg"],
            hud.vl["ES_Infotainment"]["LKAS_State_Infotainment"], s["LKAS_Alert"], s["LKAS_Dash_State"])


def preglobal():
  dbc = DBC[CAR.SUBARU_OUTBACK_PREGLOBAL][Bus.pt]
  parser = CANParser(dbc, [("ES_Distance", 20)], 2)
  data = bytes.fromhex("0100000000000000")
  for tick in range(10):
    parser.update([(10**9 + tick * 50_000_000, [(0x161, data, 2)])])
  _, result, _ = create_preglobal_es_distance(CANPacker(dbc), 0, parser.vl["ES_Distance"])
  print("Pre-global parser valid, input, repacked", parser.can_valid, data.hex(), result.hex())


def mixed_firmware(older, newer):
  fw = []
  for car in (older, newer):
    for (ecu, addr, _), versions in FW_VERSIONS[car].items():
      if (ecu in (Ecu.eps, Ecu.fwdCamera)) == (car == newer):
        fw.append(structs.CarParams.CarFw(brand="subaru", ecu=ecu, address=addr, fwVersion=versions[0]))
  print("Mixed firmware", older, newer, "exact and candidates", match_fw_to_car(fw, "", log=False))


if __name__ == "__main__":
  outback("Cruise_Resume")
  outback("Cruise_Set")
  preglobal()
  mixed_firmware(CAR.SUBARU_OUTBACK, CAR.SUBARU_OUTBACK_2023)
  mixed_firmware(CAR.SUBARU_FORESTER, CAR.SUBARU_FORESTER_2022)
