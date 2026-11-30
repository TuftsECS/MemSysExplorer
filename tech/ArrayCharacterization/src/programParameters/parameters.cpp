#include "programParameters/parameters.hpp"

#include "programParameters/ProgramOption.hpp"
#include "programParameters/ProgramPositional.hpp"
#include "settings.hpp"
#include "utility.hpp"

#include <array>
#include <optional>
#include <string_view>
#include <string>
#include <vector>
#include <iostream>
#include <algorithm>
#include <span>
#include <utility>
#include <cstddef>
#include <format>
#include <functional>

static bool printHelp(std::optional<std::string_view>) noexcept;

//==================================================

// Every option the program accepts
static constexpr std::array programOptionArray {
    mse::ProgramOption("help", 'h', "Print help message", &printHelp),
    mse::ProgramOption("uncompressed", 'u', "Print every component on its own, including the ones with only zero-values",
        [] (std::optional<std::string_view>) noexcept {
            mse::gSettings.compactComponents = false;
            return true;
        }),
    mse::ProgramOption("flat", 'f', "Print each component value on one line under its full path, like Bank.Mat.Timing.Read Latency",
        [] (std::optional<std::string_view>) noexcept {
            mse::gSettings.flatComponents = true;
            return true;
        }),
    mse::ProgramOption("raw", 'r', "Print component values as plain numbers in base units, like 5.89e-10 instead of 589.000ps",
        [] (std::optional<std::string_view>) noexcept {
            mse::gSettings.rawUnits = true;
            return true;
        })
};

//==================================================

// Every positional the program accepts (order dependent)
static constexpr std::array programPositionalArray {
    mse::ProgramPositional("config file", false, false, "Configuration file path, ./nvsim.cfg when not given",
        [] (std::string_view argument) noexcept {
            mse::gSettings.configFilePath = argument;
            return true;
        })
};

//==================================================

// Required positionals first, so the words given always fill them before any optional ones
static_assert(std::ranges::is_sorted(programPositionalArray, std::greater(), &mse::ProgramPositional::required),
        "Optional positionals must all come after required ones");

static consteval bool onlyLastVariadic() noexcept {
    for (size_t index = 0; index + 1 < programPositionalArray.size(); ++index) {
        if (programPositionalArray[index].variadic) {
            return false;
        }
    }
    return true;
}
static_assert(onlyLastVariadic(), "Only the last positional can be variadic");

//==================================================

static bool printHelp(std::optional<std::string_view>) noexcept {
    std::vector<std::string> parameters;
    for (const mse::ProgramOption& option : programOptionArray) {
        std::string param;
        if (option.shortName) {
            param += "-";
            param += *option.shortName;
            param += ", ";
        } else {
            param += "    "; // 4
        }

        param += "--";
        param += option.longName;

        if (option.argumentType == mse::ProgramOption::ArgumentType::Required) {
            param += "=";
            param += option.argumentName;
        } else if (option.argumentType == mse::ProgramOption::ArgumentType::Optional) {
            param += "[=";
            param += option.argumentName;
            param += "]";
        }

        parameters.push_back(std::move(param));
    }

    size_t width = 0;
    for (const std::string& param : parameters) {
        width = std::max(width, param.size());
    }
    for (const mse::ProgramPositional& positional : programPositionalArray) {
        width = std::max(width, positional.name.size());
    }

    std::cout << "Usage: " << mse::gSettings.programName << " [options]";
    for (const mse::ProgramPositional& positional : programPositionalArray) {
        if (positional.required) {
            std::cout << " <" << positional.name << ">";
        } else {
            std::cout << " [" << positional.name << "]";
        }
        if (positional.variadic) {
            std::cout << "...";
        }
    }
    std::cout << "\n";

    if (!programPositionalArray.empty()) {
        std::cout << "\nPositionals:\n";
        for (const mse::ProgramPositional& positional : programPositionalArray) {
            std::cout << std::format("  {:<{}} | {}\n", positional.name, width, positional.description);
        }
    }

    std::cout << "\nOptions:\n";
    for (size_t index = 0; index < parameters.size(); ++index) {
        std::cout << std::format("  {:<{}} | {}\n", parameters[index], width, programOptionArray[index].description);
    }
    mse::exit(mse::ExitCode::Success);
    return true; // Never reached
}

//==================================================

namespace mse {

const std::span<const ProgramOption> programOptions = programOptionArray;
const std::span<const ProgramPositional> programPositionals = programPositionalArray;

}
