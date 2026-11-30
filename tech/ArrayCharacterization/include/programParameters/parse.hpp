// This file declares the function that parses the command line
//
// Options are given by their long or short name
//   No argument: -a, --alpha, and short options group together like -abc
//   Required argument: -s arg, -sarg, -s=arg, --size arg, --size=arg
//   Optional argument: -c, -cX, -c=X, --color, --color=X, where the argument has to be attached
// Words that are not options fill the positionals in order, including a lone - and every word after --
// A variadic positional, which must be last, takes all the words left
//
// Unknown options, missing arguments, rejected arguments, and wrong positional counts are fatal
// An argument given to an option that takes none is only an error, the option still runs without it

#ifndef MSE_PROGRAMPARAMETERS_PARSE_HPP
#define MSE_PROGRAMPARAMETERS_PARSE_HPP

namespace mse {

void parseProgramParameters(int argc, char* argv[]) noexcept;

}

#endif
