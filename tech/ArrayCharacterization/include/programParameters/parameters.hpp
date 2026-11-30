// This file declares external symbols of the options and positionals the program accepts
// Both are listed once in constant arrays in parameters.cpp
// To add one, add it to its array with a function that writes into the global settings
// A setting keeps its default when nothing on the command line sets it

#ifndef MSE_PROGRAMPARAMETERS_PARAMETERS_HPP
#define MSE_PROGRAMPARAMETERS_PARAMETERS_HPP

#include "programParameters/ProgramOption.hpp"
#include "programParameters/ProgramPositional.hpp"

#include <span>

namespace mse {

// Views of the arrays in parameters.cpp
extern const std::span<const ProgramOption> programOptions;
extern const std::span<const ProgramPositional> programPositionals;

}

#endif
