// This file defines a positional of the program which is a word on the command line that is not an option
// The positional's function is called immediately after the word is parsed
// The function returns a success boolean
//
// A variadic positional takes every remaining word calls its function once per word
// Required plus variadic means one or more words while optional plus variadic means zero or more words

#ifndef MSE_PROGRAMPARAMETERS_PROGRAMPOSITIONAL_HPP
#define MSE_PROGRAMPARAMETERS_PROGRAMPOSITIONAL_HPP

#include <string_view>

namespace mse {

struct ProgramPositional {

    using PositionalFunction = bool (*)(std::string_view value) noexcept;

    //==================================================

    std::string_view name;
    bool required;
    bool variadic;
    std::string_view description;
    PositionalFunction function;

    //==================================================

    constexpr ProgramPositional(
        std::string_view name,
        bool required,
        bool variadic,
        std::string_view description,
        PositionalFunction function) noexcept
            : name(name),
              required(required),
              variadic(variadic),
              description(description),
              function(function) {}
};

} // namespace mse

#endif
