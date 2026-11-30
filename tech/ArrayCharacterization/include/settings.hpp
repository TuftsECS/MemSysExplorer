// This file defines the global program settings which are also affected by the program options

#ifndef MSE_SETTINGS_HPP
#define MSE_SETTINGS_HPP

#include <string_view>
#include <optional>

namespace mse {

struct Settings {
    std::string_view programName;

    std::optional<std::string_view> configFilePath;
    static constexpr std::string_view defaultConfigFilePath = "nvsim.cfg";

    // Same type sibling components print as one node and all zero components are left out
    bool compactComponents = true;

    // Components print one value per line under its full path instead of as a tree
    bool flatComponents = false;

    // Component values print as plain numbers in base units without a prefix or unit
    bool rawUnits = false;
};

inline Settings gSettings;

}

#endif
