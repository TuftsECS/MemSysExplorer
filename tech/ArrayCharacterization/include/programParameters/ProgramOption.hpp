// This file defines a command line option of the program, like -h or --help
//
// An option always has a long name and can also have a short one
// Options can have no argument, an optional argument, or a required argument
//
// The option's function is called immediately after the option is parsed
// The function gets either nullopt or the option's argument and returns a success boolean

#ifndef MSE_PROGRAMPARAMETERS_PROGRAMOPTION_HPP
#define MSE_PROGRAMPARAMETERS_PROGRAMOPTION_HPP

#include <optional>
#include <string_view>

namespace mse {

struct ProgramOption {

    enum class ArgumentType {
        None,
        Optional,
        Required
    };

    using OptionFunction = bool (*)(std::optional<std::string_view> argument) noexcept;

    //==================================================

    std::string_view longName;
    std::optional<char> shortName;
    ArgumentType argumentType;
    std::string_view argumentName;
    std::string_view description;
    OptionFunction function;

    //==================================================

    // Long name, no argument
    constexpr ProgramOption(
        std::string_view longName,
        std::string_view description,
        OptionFunction function) noexcept
            : longName(longName),
              argumentType(ArgumentType::None),
              argumentName{},
              description(description),
              function(function) {}

    // Long name, argument
    constexpr ProgramOption(
        std::string_view longName,
        ArgumentType argumentType,
        std::string_view argumentName,
        std::string_view description,
        OptionFunction function) noexcept
            : longName(longName),
              argumentType(argumentType),
              argumentName(argumentName),
              description(description),
              function(function) {}

    // Long and short name, no argument
    constexpr ProgramOption(
        std::string_view longName,
        char shortName,
        std::string_view description,
        OptionFunction function) noexcept
            : longName(longName),
              shortName(shortName),
              argumentType(ArgumentType::None),
              argumentName{},
              description(description),
              function(function) {}

    // Long and short name, argument
    constexpr ProgramOption(
        std::string_view longName,
        char shortName,
        ArgumentType argumentType,
        std::string_view argumentName,
        std::string_view description,
        OptionFunction function) noexcept
            : longName(longName),
              shortName(shortName),
              argumentType(argumentType),
              argumentName(argumentName),
              description(description),
              function(function) {}
};

} // namespace mse

#endif
