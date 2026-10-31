#include "input.hpp"

#include "log.hpp"
#include "unit.hpp"

#include <algorithm>
#include <charconv>
#include <cmath>
#include <format>
#include <string_view>

mse::unit::Number mse::unitValueFromString(const std::string& text, std::string_view unitString, int scaleExponent) {
    std::string_view remainingText = text;

    // Strip leading spaces and plus signs
    if (auto foundIdx = remainingText.find_first_not_of(" +"); foundIdx != std::string::npos) {
        remainingText.remove_prefix(foundIdx);
    } else {
        remainingText.remove_prefix(remainingText.size());
    }

    // Parsing number
    unit::Number value;
    auto [end, error] = std::from_chars(remainingText.data(), remainingText.data() + remainingText.size(), value);
    if (error != std::errc()) {
        throw std::runtime_error(std::format("Value \"{}\" is not a number", text));
    }
    remainingText.remove_prefix(end - remainingText.data()); // Advance remaining text to past the number

    // Strip intermediate spaces between number and unit string
    if (auto foundIdx = remainingText.find_first_not_of(' '); foundIdx != std::string::npos) {
        remainingText.remove_prefix(foundIdx);
    } else {
        remainingText.remove_prefix(remainingText.size());
    }

    // Strip trailing spaces after unit string
    if (auto foundIdx = remainingText.find_last_not_of(' '); foundIdx != std::string::npos) {
        remainingText.remove_suffix(remainingText.size() - (foundIdx + 1));
    } else {
        remainingText.remove_suffix(remainingText.size());
    }

    if (remainingText.empty()) { // No unit string part, so just return parsed value
        return value;
    }
    if (unitString.empty()) { // No unit string to match given, so no unit should be given in input
        throw std::runtime_error(std::format("Value \"{}\" should be a number without a unit", text));
    }
    if (!remainingText.ends_with(unitString)) { // Unit string doesn't match
        throw std::runtime_error(std::format("Value \"{}\" should be a number with unit \"{}\"", text, unitString));
    }

    // Get scale prefix power like K = 3, M = 6
    std::string_view scale = remainingText.substr(0, remainingText.size() - unitString.size());
    const auto it = std::ranges::find(unit::unitPrintScales, scale,
            [](const unit::UnitPrintScale& printScale) { return std::string_view(printScale.prefix); });
    if (it == unit::unitPrintScales.end()) {
        throw std::runtime_error(std::format("Value \"{}\" has an unknown unit scale \"{}\"", text, scale));
    }

    // Dividing for small prefixes keeps values like "10 ns" exact to the nearest double (hacky FP logic)
    int power = it->power * scaleExponent;
    if (power < 0) {
        return value / std::pow(10.0, -power);
    }
    return value * std::pow(10.0, power);
}

bool mse::YamlInputFile::verifyStrictAccess() const noexcept {
    bool result = allKeysRead(_fileRoot, "");
    if (!result) {
        log::warn(std::format("Error parsing YAML file \"{}\": strict access check failed, ensure there are no unused fields in the file", _filePath));
    }
    return result;
}

bool mse::YamlInputFile::allKeysRead(const YAML::Node& map, const std::string& prefix) const {
    bool result = true;
    for (const auto& kv : map) {
        std::string key = prefix + kv.first.as<std::string>();

        // A key that was read covers everything below it, like a whole map read into a std::map
        if (_readKeys.contains(key)) {
            continue;
        }
        if (kv.second.IsMap()) {
            result &= allKeysRead(kv.second, key + ".");
        } else {
            log::warn(std::format("Key \"{}\" not accessed in YAML input file \"{}\"", key, _filePath));
            result = false;
        }
    }

    return result;
}

YAML::Node mse::YamlInputFile::findNode(const YAML::Node& root, std::string_view key) {
    size_t dot = key.find('.');
    YAML::Node node = root[std::string(key.substr(0, dot))];
    if (dot == std::string_view::npos || !node) {
        return node;
    }
    return findNode(node, key.substr(dot + 1));
}
