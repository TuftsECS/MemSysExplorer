// This file defines a standard way of passing inputs to the program through YAML files
// A Parameter<T> holds the key it is read from, which is also its printed name, and its value once read
// Parameters can have default values so users can leave keys out of their files
//   Parameter<unit::Feature> accessWidth{"Access.Width", 0_feat} has a default value of 0 features
//   Parameter<unit::Farad> capacitance{"Storage.Capacitance"} has no default value, required from input file
// Keys of nested maps are written with dots like "Reset.Pulse"
//
// The type T alone decides what YAML shape the value has
// Values are converted by yaml-cpp's YAML::convert<T>
// Units and mapped enums get their own YAML::convert below
//
//==================================================
//
// Scalar values (like strings, bools, numbers...):
//   In YAML:
//   Read:
//     Voltage: 400mV
//
//   Parsed with:
//   Parameter<unit::Volt> voltage{"Read.Voltage", unit::Volt(0)}
//
//==================================================
//
// Fixed-length arrays (std::array<T, N>):
//   In YAML:
//   Resistances: [1 KOhm, 1 MOhm]
//
//   Parsed with:
//   Parameter<std::array<unit::Ohm, 2>> resistances{"Resistances"}
//
//==================================================
//
// Variable-length arrays (std::vector<T>):
//   In YAML:
//   Temperatures:
//     - 300
//     - 350
//     - 400
//
//   Parsed with:
//   Parameter<std::vector<int>> temperatures{"Temperatures"}
//
//==================================================
//
// Multidimensional arrays (std::vector<std::vector<T>> or std::array or mixed):
//   In YAML:
//   Table:
//     - [1, 2, 3]
//     - [4, 5]
//
//   Parsed with:
//   Parameter<std::vector<std::vector<double>>> table{"Table"}
//
//==================================================
//
// Maps with any keys (std::map<std::string, T>):
//   In YAML:
//   Pulses:
//     Reset: 40 ns
//     Set: 150 ns
//
//   Parsed with:
//   Parameter<std::map<std::string, unit::Second>> pulses{"Pulses"}
//
//==================================================
//
// Other types are read by specializing YAML::convert<T> for them, the usual yaml-cpp extension point
// For example, to read this map into a Person type
//   Key:
//     name: Simon Jarrett
//     age: 26
// Define how a Person is decoded from its node:
//   struct Person {
//       std::string name;
//       int age;
//   };
//
//   template <>
//   struct YAML::convert<Person> {
//       static bool decode(const Node& node, Person& person) {
//           person.name = node["name"].as<std::string>();
//           person.age = node["age"].as<int>();
//           return true;
//       }
//   };
//
// Then use it like any other type, including inside containers like std::vector<Person>
//   Parameter<Person> person{"Key", Person{"Connor", 23}} <- default values too
//
// A YAML file wrapper class YamlInputFile owns the opened file contents and fills parameters with found key values
// Keys which are read are tracked by YamlInputFile
// When input is done, the file object can check for "strict access" to ensure all keys in the file were used
//
// For enum values, the declarations in enumInfo.hpp are referenced for string to enum mappings
// Add a mapping declaration in that file to automatically have it be readable from files

#ifndef MSE_INPUT_HPP
#define MSE_INPUT_HPP

#include "unit.hpp"
#include "enumInfo.hpp"
#include "log.hpp"

#include "yaml-cpp/yaml.h"

#include <string>
#include <string_view>
#include <optional>
#include <exception>
#include <format>
#include <stdexcept>
#include <unordered_set>

namespace mse {

// Reads a unit value written as a bare number in base units or a number with its unit written the way it is printed
// For example "0.4", "400mV", "400 mV", "1 um^2", "3 GV/s"
unit::Number unitValueFromString(const std::string& text, std::string_view unitString, int scaleExponent);

//==================================================
// A value read from an input file under some key
// Access the value with
//   T v = parameter;
//   T v = parameter.value();

template <typename T>
class Parameter {

    friend class YamlInputFile;

private:

    std::string _key;
    std::optional<T> _value;

public:

    explicit Parameter(std::string key) : _key(std::move(key)) {}
    explicit Parameter(std::string key, T defaultValue) : _key(std::move(key)), _value(std::move(defaultValue)) {}

    const std::string& key() const noexcept { return _key; }
    auto& value(this auto& self) noexcept { return self._value.value(); }

    operator T&() noexcept { return _value.value(); }
    operator const T&() const noexcept { return _value.value(); }
};

//==================================================
// The YAML file wrapper which fills parameters using the yaml-cpp library
// After supplying a file path to the constructor, the file can be read from to fill parameters with the fill method
// If a parameter without a default can't be found, or a value can't be read, the program exits
// Once all consumers have finished filling their parameters, call verifyStrictAccess if desired
//   Every key in the file which wasn't ever read is warned about
//   This is useful for ensuring users input only correct files without excess information

class YamlInputFile {
private:

    const std::string _filePath;
    const YAML::Node _fileRoot;
    std::unordered_set<std::string> _readKeys; // Full dotted keys that were found in the file

public:

    YamlInputFile(std::string fileName) : _filePath(std::move(fileName)), _fileRoot(YAML::LoadFile(_filePath)) {}

    // Strict ownership
    // No copying or moving for simplicity
    YamlInputFile(const YamlInputFile&) = delete;
    YamlInputFile(YamlInputFile&&) = delete;
    YamlInputFile& operator=(const YamlInputFile&) = delete;
    YamlInputFile& operator=(YamlInputFile&&) = delete;

    // Fills each parameter from its key, returning true only if every parameter was found in the file
    // Parameters whose keys are missing keep their default values
    template <typename... Ts>
    bool fill(Parameter<Ts>&... parameters) noexcept {
        // Bitwise AND instead of logical AND so every parameter is filled
        return (fillOne(parameters) & ...);
    }

    const std::string& name() const noexcept { return _filePath; }
    bool verifyStrictAccess() const noexcept; // Warns about every key that was never read and returns false if there are any

private:

    template <typename T>
    bool fillOne(Parameter<T>& parameter) noexcept {
        try {
            YAML::Node node = findNode(_fileRoot, parameter._key);
            if (!node) {
                if (!parameter._value) {
                    log::fatal(std::format("Error reading YAML file \"{}\": key \"{}\" not found", _filePath, parameter._key));
                }
                return false;
            }
            _readKeys.insert(parameter._key);
            parameter._value = node.as<T>();

            return true;
        } catch (const std::exception& e) {
            log::fatal(std::format("Error reading YAML file \"{}\": key \"{}\": {}", _filePath, parameter._key, e.what()));
        }
    }

    // Finds the node of a key in which dots separate the keys of nested maps like "Reset.Pulse"
    static YAML::Node findNode(const YAML::Node& root, std::string_view key);

    // Warns about each key below the map which wasn't read where prefix is the dotted key of the map itself
    bool allKeysRead(const YAML::Node& map, const std::string& prefix) const;
};

} // namespace mse

//==================================================
// YAML::convert rules let yaml-cpp read units and mapped enums wherever they appear, even inside containers

template <typename... Ts>
struct YAML::convert<mse::unit::Unit<Ts...>> {
    static bool decode(const Node& node, mse::unit::Unit<Ts...>& value) {
        using UnitType = mse::unit::Unit<Ts...>;
        if (!node.IsScalar()) {
            throw std::runtime_error("Unit value is not a single value");
        }
        value = UnitType(mse::unitValueFromString(node.Scalar(), UnitType::unitString(), UnitType::scaleExponent()));
        return true;
    }
};

template <typename T>
requires EnumIsMapped<T>
struct YAML::convert<T> {
    static bool decode(const Node& node, T& value) {
        if (!node.IsScalar()) {
            throw std::runtime_error("Enum value is not a single value");
        }
        auto it = EnumMap<T>::fromYaml.find(node.Scalar());
        if (it == EnumMap<T>::fromYaml.cend()) {
            throw std::runtime_error(std::format("Value \"{}\" has no enum mapping", node.Scalar()));
        }
        value = it->second;
        return true;
    }
};

#endif
