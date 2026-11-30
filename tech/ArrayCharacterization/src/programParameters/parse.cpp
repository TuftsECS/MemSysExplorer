#include "programParameters/parse.hpp"
#include "programParameters/parameters.hpp"

#include "settings.hpp"
#include "log.hpp"

#include <cstddef>
#include <format>
#include <optional>
#include <string_view>

void mse::parseProgramParameters(int argc, char* argv[]) noexcept {
    if (argc > 0) {
        gSettings.programName = argv[0];
    }

    bool optionsDone = false;
    size_t positionalsRead = 0;

    for (int idx = 1; idx < argc; ++idx) {
        std::string_view currentArg = argv[idx];

        // -- signals end of options
        if (!optionsDone && currentArg == "--") {
            optionsDone = true;
            continue;
        }

        //==================================================
        // Positionals

        if (optionsDone || currentArg.size() < 2 || currentArg[0] != '-') {
            // Extra words all go to the last positional when it is variadic
            size_t positionalIdx = positionalsRead;
            if (positionalIdx >= programPositionals.size()) {
                if (programPositionals.empty() || !programPositionals.back().variadic) {
                    log::fatal(std::format("Unexpected positional \"{}\"", currentArg));
                }
                positionalIdx = programPositionals.size() - 1;
            }

            // Give current argument to its positional function
            const mse::ProgramPositional& positional = programPositionals[positionalIdx];
            positionalsRead++;
            if (!positional.function(currentArg)) {
                log::fatal(std::format("Positional {} error with \"{}\"", positional.name, currentArg));
            }
            continue;
        }

        //==================================================
        // Long options

        if (currentArg[1] == '-') {
            std::string_view name = currentArg.substr(2);
            std::optional<std::string_view> argument;

            // Testing for options with '=' like --name=out
            size_t equals = name.find('=');
            if (equals != std::string_view::npos) {
                argument = name.substr(equals + 1);
                name = name.substr(0, equals);
            }

            const mse::ProgramOption* option = nullptr;
            for (const mse::ProgramOption& candidate : programOptions) {
                if (candidate.longName == name) {
                    option = &candidate;
                    break;
                }
            }
            if (option == nullptr) {
                log::fatal(std::format("Unknown option --{}", name));
            }

            // Error when argument given to an option taking no argument
            if (option->argumentType == mse::ProgramOption::ArgumentType::None && argument) {
                log::error(std::format("Option --{} does not take an argument, ignoring \"{}\"", name, *argument));
                argument = std::nullopt;
            }

            // Fatal when no more arguments from argv can be used for an option's required argument
            if (option->argumentType == mse::ProgramOption::ArgumentType::Required && !argument) {
                if (idx + 1 >= argc) {
                    log::fatal(std::format("Option --{} requires an argument", name));
                }
                idx++;
                argument = argv[idx];
            }

            if (!option->function(argument)) {
                log::fatal(std::format("Option --{} error with \"{}\"", name, argument.value_or("")));
            }
            continue;
        }

        //==================================================
        // Short options

        for (size_t position = 1; position < currentArg.size(); ++position) {
            char name = currentArg[position];

            const mse::ProgramOption* option = nullptr;
            for (const mse::ProgramOption& candidate : programOptions) {
                if (candidate.shortName == name) {
                    option = &candidate;
                    break;
                }
            }
            if (option == nullptr) {
                log::fatal(std::format("Unknown option -{}", name));
            }

            // The characters after this letter, which are more options or this option's argument
            std::string_view rest = currentArg.substr(position + 1);

            if (option->argumentType == mse::ProgramOption::ArgumentType::None) {
                if (!option->function(std::nullopt)) {
                    log::fatal(std::format("Option -{} failed", name));
                }

                // An = can't be another option, so the rest of the word is reported and skipped
                if (!rest.empty() && rest[0] == '=') {
                    log::error(std::format("Option -{} does not take an argument, ignoring \"{}\"", name, rest.substr(1)));
                    break;
                }
                continue;
            }

            // -sarg and -s=arg both give arg
            std::optional<std::string_view> argument;
            if (!rest.empty() && rest[0] == '=') {
                argument = rest.substr(1);
            } else if (!rest.empty()) {
                argument = rest;
            }

            if (option->argumentType == mse::ProgramOption::ArgumentType::Required && !argument) {
                if (idx + 1 >= argc) {
                    log::fatal(std::format("Option -{} requires an argument", name));
                }
                idx++;
                argument = argv[idx];
            }

            if (!option->function(argument)) {
                log::fatal(std::format("Option -{} error with \"{}\"", name, argument.value_or("")));
            }

            // The rest of the word was this option's argument, so the group ends here
            break;
        }
    }

    // Required positionals come first, so only the next unfilled one needs checking
    if (positionalsRead < programPositionals.size() && programPositionals[positionalsRead].required) {
        log::fatal(std::format("Missing positional {}", programPositionals[positionalsRead].name));
    }
}
