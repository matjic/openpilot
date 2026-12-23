#include <algorithm>

#include "common/tests/native_test.h"
#include "tools/replay/replay.h"
#include "tools/replay/route.h"
#include "tools/replay/util.h"

static bool contains(const std::vector<std::string> &names, const std::string &name) {
  return std::find(names.begin(), names.end(), name) != names.end();
}

static std::vector<std::string> activeServices(uint32_t flags, std::vector<std::string> allow = {},
                                               std::vector<std::string> block = {}) {
  std::string active;
  bool logged = false;
  installMessageHandler([&](ReplyMsgType, const std::string &msg) {
    if (msg.rfind("active services: ", 0) == 0) {
      logged = true;
      active = msg.substr(std::string("active services: ").size());
    }
  });
  { Replay replay(DEMO_ROUTE, std::move(allow), std::move(block), nullptr, flags); }
  installMessageHandler(nullptr);
  REQUIRE(logged);

  std::vector<std::string> names;
  for (auto name : split(active, ',')) {
    if (name.empty()) continue;
    if (name.front() == ' ') name.erase(0, 1);
    names.push_back(std::move(name));
  }
  return names;
}

void test_replay_service_exclusions() {
  // Replay::setupServices populates active_services_ solely from replayServiceNames, logs that
  // list, and passes it to PubMaster, so matching logged active services to replayServiceNames
  // proves PubMaster never claims default-excluded services.
  const auto default_services = activeServices(REPLAY_FLAG_NONE);
  REQUIRE(default_services == replayServiceNames({}, {}, REPLAY_FLAG_NONE));
  for (const auto &name : {"bookmarkButton", "uiDebug", "userBookmark", "outbackCruiseRequest"}) {
    REQUIRE(!contains(default_services, name));
  }
  REQUIRE(contains(default_services, "carState"));

  const auto all_services = activeServices(REPLAY_FLAG_ALL_SERVICES);
  REQUIRE(all_services == replayServiceNames({}, {}, REPLAY_FLAG_ALL_SERVICES));
  for (const auto &name : {"bookmarkButton", "uiDebug", "userBookmark", "outbackCruiseRequest"}) {
    REQUIRE(contains(all_services, name));
  }

  // Explicitly allowing a default-excluded service does not override the default exclusion.
  const auto allow_default_excluded = activeServices(REPLAY_FLAG_NONE, {"outbackCruiseRequest"});
  REQUIRE(allow_default_excluded == replayServiceNames({"outbackCruiseRequest"}, {}, REPLAY_FLAG_NONE));
  REQUIRE(!contains(allow_default_excluded, "outbackCruiseRequest"));
  // --all restores the service, including when it is the only allowed service.
  const auto all_allow_default_excluded = activeServices(REPLAY_FLAG_ALL_SERVICES, {"outbackCruiseRequest"});
  REQUIRE(all_allow_default_excluded == replayServiceNames({"outbackCruiseRequest"}, {}, REPLAY_FLAG_ALL_SERVICES));
  REQUIRE(contains(all_allow_default_excluded, "outbackCruiseRequest"));
  // Explicitly blocking still excludes the service with --all.
  const auto all_block_default_excluded = activeServices(REPLAY_FLAG_ALL_SERVICES, {}, {"outbackCruiseRequest"});
  REQUIRE(all_block_default_excluded == replayServiceNames({}, {"outbackCruiseRequest"}, REPLAY_FLAG_ALL_SERVICES));
  REQUIRE(!contains(all_block_default_excluded, "outbackCruiseRequest"));
}

void test_route_ranges() {
  struct Range {
    const char *suffix;
    int begin;
    int end;
  };
  const Range ranges[] = {
    {"", 0, -1},
    {"/:15", 0, 15},
    {"/:0", 0, 0},
    {"/0:15", 0, 15},
    {"/5:15", 5, 15},
    {"/5:", 5, -1},
    {"/5", 5, 5},
    {"--5", 5, -1},
  };
  for (const std::string route : {DEMO_ROUTE, "64e16c4237493597/00000033--332a5f9d82"}) {
    const auto full = Route::parseRoute(route);
    REQUIRE(!full.str.empty());
    for (const auto &range : ranges) {
      const auto parsed = Route::parseRoute(route + range.suffix);
      REQUIRE(parsed.str == full.str);
      REQUIRE(parsed.dongle_id == full.dongle_id);
      REQUIRE(parsed.timestamp == full.timestamp);
      REQUIRE(parsed.begin_segment == range.begin);
      REQUIRE(parsed.end_segment == range.end);
    }
  }
}

int main() {
  return run_native_test([]() {
    test_route_ranges();
    test_replay_service_exclusions();
  });
}
