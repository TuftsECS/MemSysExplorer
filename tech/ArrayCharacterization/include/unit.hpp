// This file defines the Unit class which enforces basic rules for physical arithmetic
// Declaring variables as unit types improves readability by informing readers what context variables will be used in
// Variable names then don't need to include their intended unit like "powerOnVoltage"
// Comments at a variable's declaration explaining its unit are not needed since the type explicitly says the unit
// Also, using a unit type includes extra information about variables which the compiler and programmer can use to improve debugging
//
// Basic unit rules are defined in the type system for the Unit class
// Different units can't be summed together (1 farad + 1 meter = ?), but similar units can be
// Any combination of different units can be multiplied together to produce a new compounded unit
// Each individual unit in a compound unit (and single units by themselves) has its own exponent
// Normally units can't morph into others, but exceptions can be defined when it is physically accurate
//   For example, a unit of amperes * ohms is expected to convert to volts, following V = IR, so this exception can be manually defined
// In this file there are also custom literals that convert to units automatically like 5.5_V for 5.5 volts or 10_msec for 10 milliseconds
//
// Most importantly, C++ primitives like float and double will NOT implicitly convert to Unit types
// Unit objects can only be used with other Unit objects, so moving values to/from a unit context is explicit and purposeful

#ifndef MSE_UNIT_HPP
#define MSE_UNIT_HPP

#include <cmath>
#include <string>
#include <format>
#include <iostream>
#include <array>
#include <charconv>
#include <cstdlib>
#include <algorithm>
#include <cstddef>

namespace mse::unit {

//==================================================
// Unique classes of units used by the compiler to distinguish unit types
// Units with different UnitType values wont mix

enum class UnitType {
    Second,
    Meter,
    Feature,
    Volt,
    Ohm,
    Farad,
    Ampere,
    Siemens,
    Joule,
    Watt,
    DegreeC,
    Kelvin,
    // "Bits" instead of "Bit" to avoid confusing in syntax
    // ex does Bit b; mean b is the value of a single bit or a unit of a number of bits?
    Bits,
    Bytes
};

//==================================================
// A basic building block of a Unit type
// Compound units are made of multiple UnitAtom types (singular units are represented with a single UnitAtom)
// The UnitAtom captures a UnitType and its associated exponent like meters^3 or volts^2
// The UnitAtomType concept is used to enforce UnitAtom types are passed to templates below

template <UnitType Type, int Exponent>
struct UnitAtom {
    static constexpr UnitType type = Type;
    static constexpr int exponent = Exponent;

    static constexpr const char* unitString() noexcept {
        if constexpr (type == UnitType::Second) {
            return "s";
        } else if constexpr (type == UnitType::Meter) {
            return "m";
        } else if constexpr (type == UnitType::Feature) {
            return "feat";
        } else if constexpr (type == UnitType::Volt) {
            return "V";
        } else if constexpr (type == UnitType::Ohm) {
            return "Ohm";
        } else if constexpr (type == UnitType::Farad) {
            return "F";
        } else if constexpr (type == UnitType::Ampere) {
            return "A";
        } else if constexpr (type == UnitType::Siemens) {
            return "S";
        } else if constexpr (type == UnitType::Joule) {
            return "J";
        } else if constexpr (type == UnitType::Watt) {
            return "W";
        } else if constexpr (type == UnitType::DegreeC) {
            return "degC";
        } else if constexpr (type == UnitType::Kelvin) {
            return "K";
        } else if constexpr (type == UnitType::Bits) {
            return "b";
        } else if constexpr (type == UnitType::Bytes) {
            return "B";
        } else {
            static_assert(false);
        }
    }

    static constexpr const char* unitFractionSeparator() noexcept {
        if constexpr (exponent < 0) {
            return "/";
        } else {
            return "*";
        }
    }
};

template <typename T>
concept UnitAtomType = requires {
    { T::type } -> std::convertible_to<UnitType>;
    { T::exponent } -> std::convertible_to<int>;
};

//==================================================
// Scale prefixes used when printing units, smallest first
// power is the prefix's power of ten
// A value printed with a prefix is below bound in base units and is multiplied by multiplier, both raised to the unit's exponent
// The literals are kept as written so printed values match the original if chain exactly

struct UnitPrintScale {
    const char* prefix;
    int power;
    double bound;
    double multiplier;
};

inline constexpr std::array<UnitPrintScale, 11> unitPrintScales{{
    {"a", -18, 1e-15, 1e18},
    {"f", -15, 1e-12, 1e15},
    {"p", -12, 1e-9, 1e12},
    {"n", -9, 1e-6, 1e9},
    {"u", -6, 1e-3, 1e6},
    {"m", -3, 1e0, 1e3},
    {"", 0, 1e3, 1e0},
    {"K", 3, 1e6, 1e-3},
    {"M", 6, 1e9, 1e-6},
    {"G", 9, 1e12, 1e-9},
    {"T", 12, 1e15, 1e-12}
}};

//==================================================
// Forward declaration for struct holding conversion rules, more information below

template <typename>
struct UnitConversion;

//==================================================
// The actual Unit class which wraps a single value and enforces the strict arithmetic rules between other Unit objects
// Parameterized by a template parameter pack Atoms... of UnitAtom types

template <UnitAtomType... Atoms>
class Unit {
    
    // Helper structs required by the Unit class are kept private
    // Some functions require accessing other Units' structs,
    // So this friend declaration lets all Unit types share with each other
    template <UnitAtomType...>
    friend class Unit;

public:

    using UnitValueType = double; // Type that each Unit wraps and naturally operates on

    // Explicit constructors prevent implicit conversion from other types
    explicit constexpr Unit() noexcept : _value(0) {}
    explicit constexpr Unit(UnitValueType value) noexcept : _value(value) {}

    // A special implicit constructor just for unitless/Number values
    constexpr Unit(UnitValueType value) noexcept requires(sizeof...(Atoms) == 0) : _value(value) {}

private:

    // The single wrapped value
    UnitValueType _value;

private:

    // Returns true if the atom T is found in this Unit type
    template <UnitAtomType T>
    static consteval bool containsAtom() noexcept {
        return (std::is_same_v<Atoms, T> || ...);
    }

    // Returns true if all atoms in Ts are in this Unit type AND all atoms in this type are in Ts (set equality)
    // Special because Unit types with the same UnitAtom types but different ordering compare equal
    template <UnitAtomType... Ts>
    static consteval bool containsEquivalentAtoms() noexcept {
        return (containsAtom<Ts>() && ...) && (Unit<Ts...>::template containsAtom<Atoms>() && ...);
    }

    template <UnitAtomType... Ts>
    static consteval bool containsEquivalentAtoms(Unit<Ts...>) noexcept {
        return (containsAtom<Ts>() && ...) && (Unit<Ts...>::template containsAtom<Atoms>() && ...);
    }

    //==================================================
    //
    // DO NOT TRY TO INTERPRET THESE STRUCT DEFINITIONS!!! JUST READ THEIR COMMENTS!!! SAVE YOURSELF TIME!!!
    // These structs use recursive partial template specialization tricks to let the Unit type be compile-time friendly
    //
    //==================================================

    // Appends a UnitAtom type to the end of a Unit's Atoms... list
    // Use like typename MergeSingleAtom<Unit<*empty*>, Unit<*existing atoms*>, UnitAtomToMerge>::type
    template <typename, typename, typename>
    struct MergeSingleAtom;

    template <UnitAtomType... Ts, UnitAtomType U, UnitAtomType... Us, UnitAtomType V>
    requires (U::type == V::type && U::exponent != -V::exponent)
    struct MergeSingleAtom<Unit<Ts...>, Unit<U, Us...>, V> {
        using type = Unit<Ts..., UnitAtom<U::type, U::exponent + V::exponent>, Us...>;
    };

    template <UnitAtomType... Ts, UnitAtomType U, UnitAtomType... Us, UnitAtomType V>
    requires (U::type == V::type && U::exponent == -V::exponent)
    struct MergeSingleAtom<Unit<Ts...>, Unit<U, Us...>, V> {
        using type = Unit<Ts..., Us...>;
    };

    template <UnitAtomType... Ts, UnitAtomType U, UnitAtomType... Us, UnitAtomType V>
    requires (U::type != V::type)
    struct MergeSingleAtom<Unit<Ts...>, Unit<U, Us...>, V> {
        using type = MergeSingleAtom<Unit<Ts..., U>, Unit<Us...>, V>::type;
    };

    template <UnitAtomType... Ts, UnitAtomType V>
    struct MergeSingleAtom<Unit<Ts...>, Unit<>, V> {
        using type = Unit<Ts..., V>;
    };

    // Appends a list of UnitAtom types to the end of a Unit's Atoms... list
    // Use like typename MergeManyAtoms<Unit<*existing atoms*>, Unit<*atoms to append*>>::type
    template <typename, typename>
    struct MergeManyAtoms;

    template <UnitAtomType... Ts, UnitAtomType U, UnitAtomType... Us>
    struct MergeManyAtoms<Unit<Ts...>, Unit<U, Us...>> {
        using type = MergeManyAtoms<typename MergeSingleAtom<Unit<>, Unit<Ts...>, U>::type, Unit<Us...>>::type;
    };

    template <UnitAtomType... Ts>
    struct MergeManyAtoms<Unit<Ts...>, Unit<>> {
        using type = Unit<Ts...>;
    };

    // Gets a Unit and its Atoms... list but with each exponent negated
    // Use like typename ReciprocalAtoms<Unit<*empty*>, Unit<*existing atoms*>>::type
    template <typename, typename>
    struct ReciprocalAtoms;

    template <UnitAtomType... Ts, UnitAtomType U, UnitAtomType... Us>
    struct ReciprocalAtoms<Unit<Ts...>, Unit<U, Us...>> {
        using type = ReciprocalAtoms<Unit<Ts..., UnitAtom<U::type, -U::exponent>>, Unit<Us...>>::type;
    };

    template <UnitAtomType... Ts>
    struct ReciprocalAtoms<Unit<Ts...>, Unit<>> {
        using type = Unit<Ts...>;
    };

    // Gets all the UnitAtom types in this Unit's Atoms... list that are also in another Unit's list
    // Use like typename CommonAtoms<Unit<*empty*>, Unit<*existing atoms*>>::type
    template <typename, typename>
    struct CommonAtoms;

    template <UnitAtomType... Ts, UnitAtomType U, UnitAtomType... Us>
    requires (containsAtom<U>())
    struct CommonAtoms<Unit<Ts...>, Unit<U, Us...>> {
        using type = CommonAtoms<Unit<Ts..., U>, Unit<Us...>>::type;
    };

    template <UnitAtomType... Ts, UnitAtomType U, UnitAtomType... Us>
    requires (!containsAtom<U>())
    struct CommonAtoms<Unit<Ts...>, Unit<U, Us...>> {
        using type = CommonAtoms<Unit<Ts...>, Unit<Us...>>::type;
    };

    template <UnitAtomType... Ts>
    struct CommonAtoms<Unit<Ts...>, Unit<>> {
        using type = Unit<Ts...>;
    };

    // Opposite of CommonAtoms, gets all the UnitAtom types in this Unit's Atoms... list which are NOT in another Unit's list
    // Use like DifferentAtomsType<*other atoms*>
    template <UnitAtomType... Ts>
    using DifferentAtomsType = MergeManyAtoms<Unit, typename ReciprocalAtoms<Unit<>, typename CommonAtoms<Unit<>, Unit<Ts...>>::type>::type>::type;

    // Returns the UnitAtom at index I in a Unit's Atoms... list
    // Use like typename AtomAt<Unit<*atoms to index*>, index>::type
    template <typename, int>
    struct AtomAt;

    template <UnitAtomType T, UnitAtomType... Ts, int I>
    struct AtomAt<Unit<T, Ts...>, I> {
        using type = AtomAt<Unit<Ts...>, I - 1>::type;
    };

    template <UnitAtomType T, UnitAtomType... Ts>
    struct AtomAt<Unit<T, Ts...>, 0> {
        using type = T;
    };

    template <int I>
    struct AtomAt<Unit<>, I> {
        using type = void;
    };

    //==================================================
    //
    // End of evil structs
    //
    //==================================================

public:

    //==================================================
    // Unit X Unit operations
    //
    // Unit + Unit, Unit += Unit
    // Unit - Unit, Unit -= Unit
    // Unit * Unit
    // Unit / Unit

    template <UnitAtomType... Ts>
    requires (containsEquivalentAtoms<Ts...>())
    constexpr Unit operator+(Unit<Ts...> u) const noexcept {
        return Unit(_value + u._value);
    }

    template <UnitAtomType... Ts>
    requires (containsEquivalentAtoms<Ts...>())
    constexpr Unit& operator+=(Unit<Ts...> u) noexcept {
        _value += u._value;
        return *this;
    }

    template <UnitAtomType... Ts>
    requires (containsEquivalentAtoms<Ts...>())
    constexpr Unit operator-(Unit<Ts...> u) const noexcept {
        return Unit(_value - u._value);
    }

    template <UnitAtomType... Ts>
    requires (containsEquivalentAtoms<Ts...>())
    constexpr Unit& operator-=(Unit<Ts...> u) noexcept {
        _value -= u._value;
        return *this;
    }

    template <UnitAtomType... Ts>
    constexpr auto operator*(Unit<Ts...> u) const noexcept {
        return typename MergeManyAtoms<Unit, Unit<Ts...>>::type(_value * u._value);
    }

    template <UnitAtomType... Ts>
    constexpr auto operator/(Unit<Ts...> u) const noexcept {
        return typename MergeManyAtoms<Unit, typename ReciprocalAtoms<Unit<>, Unit<Ts...>>::type>::type(_value / u._value);
    }

    //==================================================
    // Unit X primitive operations
    //
    // Unit * primitive, Unit *= primitive
    // Unit / primitive, Unit /= primitive

    constexpr Unit operator*(UnitValueType v) const noexcept {
        return Unit(_value * v);
    }

    constexpr Unit& operator*=(UnitValueType v) noexcept {
        _value *= v;
        return *this;
    }

    constexpr Unit operator/(UnitValueType v) const noexcept {
        return Unit(_value / v);
    }

    constexpr Unit& operator/=(UnitValueType v) noexcept {
        _value /= v;
        return *this;
    }

    //==================================================
    // Primitive X Unit operations
    //
    // Primitive * Unit
    // Primitive / Unit

    friend constexpr Unit operator*(UnitValueType v, Unit u) noexcept {
        return Unit(v * u._value);
    }

    friend constexpr auto operator/(UnitValueType v, Unit u) noexcept {
        return typename ReciprocalAtoms<Unit<>, Unit>::type(v / u._value);
    }

    //==================================================
    // Conversion operators to other Unit types
    // The first one is for Unit types with the same UnitAtom types, but could be ordered differently
    //   Either way, this conversion is clean and the converting type is returned because the units are practically equal
    // The second one is for Unit types with differing UnitAtom types
    //   Common types are removed from the original type and converting type, then a conversion rule is searched on the differing types only
    //   Only works if a conversion rule defined with a UnitConversion struct matches the different types
    //   This indicates a rule from the remainder of the current type exists to the remainder of the converting type
    //   The result is the full converting type

    template <UnitAtomType... Ts>
    requires (containsEquivalentAtoms<Ts...>())
    constexpr operator Unit<Ts...>() const noexcept {
        return Unit<Ts...>(_value);
    }

    template <UnitAtomType... Ts>
    requires (!containsEquivalentAtoms<Ts...>()) &&
             (UnitConversion<DifferentAtomsType<Ts...>>::type::containsEquivalentAtoms(typename Unit<Ts...>::template DifferentAtomsType<Atoms...>{}))
    constexpr operator Unit<Ts...>() const noexcept {
        if constexpr ( requires { UnitConversion<DifferentAtomsType<Ts...>>::convert; } ) {
            return Unit<Ts...>(UnitConversion<DifferentAtomsType<Ts...>>::convert(_value));
        } else {
            return Unit<Ts...>(_value);
        }
    }

    //==================================================
    // Conversion operators and a function to decay into the underlying value
    // Casting to the underlying type is allowed only in explicit contexts like static_cast<UnitValueType>(unit)
    // But implicit casting is allowed whenever the Unit type is "unitless" with an empty UnitAtom list (Unit<>)
    //   This makes it easy to write things like ratios as double R = metersA / metersB if metersA and metersB are of the same Unit type
    // Implicit casting is also allowed whenever a conversion rule exists and results in an "unitless" type
    // A basic value() function returns a copy of the wrapped value for read-only access

    explicit constexpr operator UnitValueType() const noexcept {
        return _value;
    }

    constexpr operator UnitValueType() const noexcept requires (sizeof...(Atoms) == 0) {
        return _value;
    }

    constexpr operator UnitValueType() const noexcept
    requires std::same_as<typename UnitConversion<Unit<Atoms...>>::type, Unit<>> {
        return _value;
    }

    constexpr UnitValueType value() const noexcept {
        return _value;
    }

    //==================================================
    // The spaceship operator automatically defines all comparison operators so Unit types can be compared naturally

    constexpr auto operator<=>(const Unit&) const noexcept = default;

    //==================================================
    // A handy string function that automatically scales and adds units to the unit value for printing
    // If scaleUnit == true, the number is adjusted with a scale prefix so it reads between 1 and 1000
    //   For example 0.010 volts -> "10.000mV"
    //   And 0.0005 farads -> "500.000uF"
    //   Negative values scale by their size, so -0.4 volts -> "-400.000mV"
    // Otherwise the true value at a scale of 1 is used
    //   For example 0.0005 volts -> "0.0005V"
    // The prefix scales the first unit before its exponent applies, like "um^2" or "ns^-1"
    //   So squared units read between 1 and 1000000, and 4e9 per second -> "4.000ns^-1"
    // A value that rounds up to the next prefix uses that prefix, so 999.9999 volts -> "1.000KV"
    // Values beyond the smallest or largest prefix use that prefix, except large values of positive exponents which aren't scaled
    // The unit is placed directly aginst the number
    // No exponent is shown for exponents of 1

    std::string toString(int precision = 3, bool scaleUnit = true, std::chars_format format = std::chars_format::fixed) const {
        if (_value == 0) {
            return "0" + unitString();
        }

        // The printed number in format with precision digits
        auto formatNumber = [precision, format](UnitValueType number) {
            switch (format) {
                case std::chars_format::scientific:
                    return std::format("{:.{}e}", number, precision);
                case std::chars_format::general:
                    return std::format("{:.{}g}", number, precision);
                default:
                    return std::format("{:.{}f}", number, precision);
            }
        };

        UnitValueType v = _value;
        std::string scale;
        if constexpr (scaleExponent() != 0) {
            if (scaleUnit) {
                constexpr int exponent = scaleExponent();
                constexpr int lastScale = static_cast<int>(unitPrintScales.size()) - 1;
                UnitValueType window = std::pow(1e3, std::abs(exponent)); // Printed numbers stay below this

                // The number printed in front of the prefix at index i
                auto scaledValue = [this](int i) {
                    if constexpr (exponent > 0) {
                        return _value * std::pow(unitPrintScales[i].multiplier, exponent);
                    } else {
                        // Always scaling by a positive power of ten keeps values like 1e9 per second exact
                        int power = -unitPrintScales[i].power * exponent;
                        return power >= 0 ? _value * std::pow(10.0, power) : _value / std::pow(10.0, -power);
                    }
                };

                // Positive exponents scan up from the smallest prefix, and negative exponents scan down from the largest
                // Each step changes the printed number by a factor of the window, so the first one that fits reads within it
                int index = -1;
                if constexpr (exponent > 0) {
                    UnitValueType magnitude = std::abs(_value);
                    for (int i = 0; i <= lastScale && index < 0; ++i) {
                        if (magnitude < std::pow(unitPrintScales[i].bound, exponent)) {
                            index = i;
                        }
                    }
                } else {
                    index = 0;
                    for (int i = lastScale; i >= 0; --i) {
                        if (std::abs(scaledValue(i)) < window) {
                            index = i;
                            break;
                        }
                    }
                }

                if (index >= 0) {
                    // Move to the next prefix when rounding pushes the printed number up to the window
                    int nextIndex = exponent > 0 ? index + 1 : index - 1;
                    std::string rounded = formatNumber(std::abs(scaledValue(index)));
                    UnitValueType roundedValue = 0;
                    std::from_chars(rounded.data(), rounded.data() + rounded.size(), roundedValue);
                    if (roundedValue >= window && nextIndex >= 0 && nextIndex <= lastScale) {
                        index = nextIndex;
                    }

                    v = scaledValue(index);
                    scale = unitPrintScales[index].prefix;
                }
            }
        }

        return formatNumber(v) + scale + unitString();
    }

    //==================================================
    // The unit part of a printed value without the scale prefix, like "V", "feat^2", "s^-1", or "J/m^2"
    // The first unit shows any exponent other than 1
    // Later units are separated by "*" or "/" and show the size of their exponent when it isn't 1

    static std::string unitString() {
        constexpr std::array<const char*, sizeof...(Atoms)> units{ Atoms::unitString()... };
        constexpr std::array<const char*, sizeof...(Atoms)> separators{ Atoms::unitFractionSeparator()... };
        constexpr std::array<int, sizeof...(Atoms)> exponents{ Atoms::exponent... };

        std::string allUnits;
        for (size_t i = 0; i < sizeof...(Atoms); ++i) {
            int exp = exponents[i];
            if (i > 0) {
                allUnits += separators[i];
                exp = std::abs(exp);
            }
            allUnits += units[i];
            if (exp != 1) {
                allUnits += "^" + std::to_string(exp);
            }
        }

        return allUnits;
    }

    // The exponent a scale prefix is raised to, which is the first unit's exponent since prefixes attach to it
    // For example the "u" of "um^2" scales by 1e-12, and unitless values have no prefix

    static constexpr int scaleExponent() noexcept {
        if constexpr (sizeof...(Atoms) > 0) {
            return AtomAt<Unit, 0>::type::exponent;
        } else {
            return 0;
        }
    }
};

// Custom stream insertion operator to print units naturally with toString
// Follows the stream's precision and floating point format
template<typename... Ts>
inline std::ostream& operator<<(std::ostream& stream, Unit<Ts...> u) {
    std::ios_base::fmtflags floatField = stream.flags() & std::ios_base::floatfield;
    std::chars_format format = std::chars_format::general;
    if (floatField == std::ios_base::fixed) {
        format = std::chars_format::fixed;
    } else if (floatField == std::ios_base::scientific) {
        format = std::chars_format::scientific;
    }

    return stream << u.toString(static_cast<int>(stream.precision()), true, format);
}

//==================================================
// Shorthand types for writing each UnitType in a UnitAtom to make compound units

template <int Exponent = 1>
using SecondAtom = UnitAtom<UnitType::Second, Exponent>;

template <int Exponent = 1>
using MeterAtom = UnitAtom<UnitType::Meter, Exponent>;

template <int Exponent = 1>
using FeatureAtom = UnitAtom<UnitType::Feature, Exponent>;

template <int Exponent = 1>
using VoltAtom = UnitAtom<UnitType::Volt, Exponent>;

template <int Exponent = 1>
using OhmAtom = UnitAtom<UnitType::Ohm, Exponent>;

template <int Exponent = 1>
using FaradAtom = UnitAtom<UnitType::Farad, Exponent>;

template <int Exponent = 1>
using AmpereAtom = UnitAtom<UnitType::Ampere, Exponent>;

template <int Exponent = 1>
using SiemensAtom = UnitAtom<UnitType::Siemens, Exponent>;

template <int Exponent = 1>
using JouleAtom = UnitAtom<UnitType::Joule, Exponent>;

template <int Exponent = 1>
using WattAtom = UnitAtom<UnitType::Watt, Exponent>;

template <int Exponent = 1>
using DegreeCAtom = UnitAtom<UnitType::DegreeC, Exponent>;

template <int Exponent = 1>
using KelvinAtom = UnitAtom<UnitType::Kelvin, Exponent>;

template <int Exponent = 1>
using BitsAtom = UnitAtom<UnitType::Bits, Exponent>;

template <int Exponent = 1>
using BytesAtom = UnitAtom<UnitType::Bytes, Exponent>;

//==================================================
// Shorthand types for common units to use instead of writing out Unit<...>

using Number = Unit<>::UnitValueType;

using Second = Unit<SecondAtom<>>;
template <int Exponent>
using SecondExp = Unit<SecondAtom<Exponent>>;

using Meter = Unit<MeterAtom<>>;
template <int Exponent>
using MeterExp = Unit<MeterAtom<Exponent>>;

using Feature = Unit<FeatureAtom<>>;
template <int Exponent>
using FeatureExp = Unit<FeatureAtom<Exponent>>;

using Volt = Unit<VoltAtom<>>;
template <int Exponent>
using VoltExp = Unit<VoltAtom<Exponent>>;

using Ohm = Unit<OhmAtom<>>;
template <int Exponent>
using OhmExp = Unit<OhmAtom<Exponent>>;

using Farad = Unit<FaradAtom<>>;
template <int Exponent>
using FaradExp = Unit<FaradAtom<Exponent>>;

using Ampere = Unit<AmpereAtom<>>;
template <int Exponent>
using AmpereExp = Unit<AmpereAtom<Exponent>>;

using Siemens = Unit<SiemensAtom<>>;
template <int Exponent>
using SiemensExp = Unit<SiemensAtom<Exponent>>;

using Joule = Unit<JouleAtom<>>;
template <int Exponent>
using JouleExp = Unit<JouleAtom<Exponent>>;

using Watt = Unit<WattAtom<>>;
template <int Exponent>
using WattExp = Unit<WattAtom<Exponent>>;

using DegreeC = Unit<DegreeCAtom<>>;
template <int Exponent>
using DegreeCExp = Unit<DegreeCAtom<Exponent>>;

using Kelvin = Unit<KelvinAtom<>>;
template <int Exponent>
using KelvinExp = Unit<KelvinAtom<Exponent>>;

using Bits = Unit<BitsAtom<>>;
template <int Exponent>
using BitsExp = Unit<BitsAtom<Exponent>>;

using Bytes = Unit<BytesAtom<>>;
template <int Exponent>
using BytesExp = Unit<BytesAtom<Exponent>>;

//==================================================
// Conversion rules for units to allow basic physical equivalencies to exist in Unit operations
// So you can naturally write conversions like Volt v = Ampere(...) * Ohm(...) without needing .value() to arbitrate
// Exponents must match exactly because multistep conversion of type and exponent at the same time is not possible
//   Defining resistance^E * conductance^E = none will not allow resistance^2 * conductance^1 = resistance^1
//   Conversions only happen on the final assignment to a new unit
//   So the remainder types would be resistance^2, conductance^1 into resistance^1 which has no match
// To add a new conversion rule, define a partial or full specialization of struct UnitConversion
//   The first and only template parameter is the Unit being converted
//   Inside the struct, declare a type named "type" that is the equivalent Unit type to convert to
//   Declaring the type inside the struct instead of as a second template parameter allows for conversion to Unit types with different UnitAtom orders
// Unfortunately, because of how the type system works, one specialization must be provided for each possible ordering of atoms
// Also, conversions are one-way, so reciprocal definitions need two specializations for A -> B and B -> A
// TODO see if there is a better, more compact way to do this without using helper macros

// For Atom1 = 1 / Atom2 relationships
// Unit<Atom1<E>> -> Unit<Atom2<-E>>
// Unit<Atom2<E>> -> Unit<Atom1<-E>>
// Unit<Atom1<E>, Atom2<E>> -> Unit<>
// Unit<Atom2<E>, Atom1<E>> -> Unit<>
#define UnitConversionReciprocalAtoms(Atom1, Atom2) \
template <int Exponent> struct UnitConversion<Unit<Atom1<Exponent>>> { \
    using type = Unit<Atom2<-Exponent>>; \
}; \
template <int Exponent> struct UnitConversion<Unit<Atom2<Exponent>>> { \
    using type = Unit<Atom1<-Exponent>>; \
}; \
template <int Exponent> struct UnitConversion<Unit<Atom1<Exponent>, Atom2<Exponent>>> { \
    using type = Unit<>; \
}; \
template <int Exponent> struct UnitConversion<Unit<Atom2<Exponent>, Atom1<Exponent>>> { \
    using type = Unit<>; \
}; \

// For f(Atom1) = Atom2 relationships
// Unit<Atom1<E>> -> Unit<Atom2<-E>>
// Unit<Atom1<E>, Atom2<-E>> -> Unit<>
#define UnitConversionSimilarAtoms(Atom1, Atom2, f) \
template <int Exponent> struct UnitConversion<Unit<Atom1<Exponent>>> { \
    using type = Unit<Atom2<Exponent>>; \
    static Unit<>::UnitValueType convert(Unit<>::UnitValueType value) { \
        return f(value); \
    } \
}; \
template <int Exponent> struct UnitConversion<Unit<Atom1<Exponent>, Atom2<-Exponent>>> { \
    using type = Unit<>; \
    static Unit<>::UnitValueType convert(Unit<>::UnitValueType value) { \
        return f(value); \
    } \
}; \

// For Atom1 * Atom2 = ResultAtom relationships
// Unit<Atom1<E>, Atom2<E>> -> Unit<ResultAtom<E>>
// Unit<Atom2<E>, Atom1<E>> -> Unit<ResultAtom<E>>
#define UnitConversion2Atoms(Atom1, Atom2, ResultAtom) \
template <int Exponent> struct UnitConversion<Unit<Atom1<Exponent>, Atom2<Exponent>>> { \
    using type = Unit<ResultAtom<Exponent>>; \
}; \
template <int Exponent> struct UnitConversion<Unit<Atom2<Exponent>, Atom1<Exponent>>> { \
    using type = Unit<ResultAtom<Exponent>>; \
};

// For Atom1 * Atom2 = ResultAtom relationships with differing exponents
// Unit<Atom1<E1>, Atom2<E2>> -> Unit<ResultAtom<ER>>
// Unit<Atom2<E2>, Atom1<E1>> -> Unit<ResultAtom<ER>>
#define UnitConversion2AtomsExponents(Atom1, E1, Atom2, E2, ResultAtom, ER) \
template <> struct UnitConversion<Unit<Atom1<E1>, Atom2<E2>>> { \
    using type = Unit<ResultAtom<ER>>; \
}; \
template <> struct UnitConversion<Unit<Atom2<E2>, Atom1<E1>>> { \
    using type = Unit<ResultAtom<ER>>; \
};

UnitConversionReciprocalAtoms(OhmAtom, SiemensAtom)

UnitConversion2Atoms(OhmAtom, FaradAtom, SecondAtom)
UnitConversion2Atoms(AmpereAtom, OhmAtom, VoltAtom)
UnitConversion2Atoms(AmpereAtom, VoltAtom, WattAtom)
UnitConversion2AtomsExponents(FaradAtom, 1, VoltAtom, 2, JouleAtom, 1)
UnitConversion2AtomsExponents(VoltAtom, 1, AmpereAtom, -1, OhmAtom, 1)
UnitConversion2AtomsExponents(FaradAtom, 1, SecondAtom, -1, SiemensAtom, 1)

UnitConversionSimilarAtoms(BitsAtom, BytesAtom, [](auto bits) { return bits / 8; })
UnitConversionSimilarAtoms(BytesAtom, BitsAtom, [](auto bytes) { return bytes * 8; })

UnitConversionSimilarAtoms(DegreeCAtom, KelvinAtom, [](auto degC) { return degC + 273.15; })
UnitConversionSimilarAtoms(KelvinAtom, DegreeCAtom, [](auto kelvin) { return kelvin - 273.15; })

#undef UnitConversion2AtomsExponents
#undef UnitConversion2Atoms
#undef UnitConversionSimilarAtoms
#undef UnitConversionReciprocalAtoms

//==================================================
// Literal value definitions for easy ways to write out constant unit values
// Instead of writing Volt(1.5), these literals allow 1.5_V instead for better readability
//
// Seconds:
//   _s
//   _ms
//   _us
//   _ps
// Meters:
//   _m
//   _mm
//   _um
//   _nm
// Features:
//   _feat
// Volts:
//   _V
//   _mV
//   _uV
//   _nV
// Ohms:
//   _Ohm
//   _mOhm
//   _uOhm
//   _nOhm
// Farads:
//   _F
//   _mF
//   _uF
//   _nF
//   _pF
//   _fF
// Amperes:
//   _A
//   _mA
//   _uA
//   _nA
// Siemens:
//   _S
//   _mS
//   _uS
//   _nS
// Joules:
//   _J
//   _mJ
//   _uJ
//   _nJ
// Watts:
//   _W
//   _mW
//   _uW
//   _nW
// DegreeCs:
//   _degC
// Kelvins:
//   _K
// Bits:
//   _b
//   _Kb
//   _Mb
//   _Gb
//   _Tb
// Bytes:
//   _B
//   _KB
//   _MB
//   _GB
//   _TB

constexpr Second operator""_s(long double value) noexcept {
    return Second(value);
}
constexpr Second operator""_s(unsigned long long int value) noexcept {
    return Second(value);
}
constexpr Second operator""_ms(long double value) noexcept {
    return Second(value * 1e-3);
}
constexpr Second operator""_ms(unsigned long long int value) noexcept {
    return Second(value * 1e-3);
}
constexpr Second operator""_us(long double value) noexcept {
    return Second(value * 1e-6);
}
constexpr Second operator""_us(unsigned long long int value) noexcept {
    return Second(value * 1e-6);
}
constexpr Second operator""_ns(long double value) noexcept {
    return Second(value * 1e-9);
}
constexpr Second operator""_ns(unsigned long long int value) noexcept {
    return Second(value * 1e-9);
}
constexpr Second operator""_ps(long double value) noexcept {
    return Second(value * 1e-12);
}
constexpr Second operator""_ps(unsigned long long int value) noexcept {
    return Second(value * 1e-12);
}

constexpr Meter operator""_m(long double value) noexcept {
    return Meter(value);
}
constexpr Meter operator""_m(unsigned long long int value) noexcept {
    return Meter(value);
}
constexpr Meter operator""_mm(long double value) noexcept {
    return Meter(value * 1e-3);
}
constexpr Meter operator""_mm(unsigned long long int value) noexcept {
    return Meter(value * 1e-3);
}
constexpr Meter operator""_um(long double value) noexcept {
    return Meter(value * 1e-6);
}
constexpr Meter operator""_um(unsigned long long int value) noexcept {
    return Meter(value * 1e-6);
}
constexpr Meter operator""_nm(long double value) noexcept {
    return Meter(value * 1e-9);
}
constexpr Meter operator""_nm(unsigned long long int value) noexcept {
    return Meter(value * 1e-9);
}

constexpr Feature operator""_feat(long double value) noexcept {
    return Feature(value);
}
constexpr Feature operator""_feat(unsigned long long int value) noexcept {
    return Feature(value);
}

constexpr Volt operator""_V(long double value) noexcept {
    return Volt(value);
}
constexpr Volt operator""_V(unsigned long long int value) noexcept {
    return Volt(value);
}
constexpr Volt operator""_mV(long double value) noexcept {
    return Volt(value * 1e-3);
}
constexpr Volt operator""_mV(unsigned long long int value) noexcept {
    return Volt(value * 1e-3);
}
constexpr Volt operator""_uV(long double value) noexcept {
    return Volt(value * 1e-6);
}
constexpr Volt operator""_uV(unsigned long long int value) noexcept {
    return Volt(value * 1e-6);
}
constexpr Volt operator""_nV(long double value) noexcept {
    return Volt(value * 1e-9);
}
constexpr Volt operator""_nV(unsigned long long int value) noexcept {
    return Volt(value * 1e-9);
}

constexpr Ohm operator""_Ohm(long double value) noexcept {
    return Ohm(value);
}
constexpr Ohm operator""_Ohm(unsigned long long int value) noexcept {
    return Ohm(value);
}
constexpr Ohm operator""_mOhm(long double value) noexcept {
    return Ohm(value * 1e-3);
}
constexpr Ohm operator""_mOhm(unsigned long long int value) noexcept {
    return Ohm(value * 1e-3);
}
constexpr Ohm operator""_uOhm(long double value) noexcept {
    return Ohm(value * 1e-6);
}
constexpr Ohm operator""_uOhm(unsigned long long int value) noexcept {
    return Ohm(value * 1e-6);
}
constexpr Ohm operator""_nOhm(long double value) noexcept {
    return Ohm(value * 1e-9);
}
constexpr Ohm operator""_nOhm(unsigned long long int value) noexcept {
    return Ohm(value * 1e-9);
}

constexpr Farad operator""_F(long double value) noexcept {
    return Farad(value);
}
constexpr Farad operator""_F(unsigned long long int value) noexcept {
    return Farad(value);
}
constexpr Farad operator""_mF(long double value) noexcept {
    return Farad(value * 1e-3);
}
constexpr Farad operator""_mF(unsigned long long int value) noexcept {
    return Farad(value * 1e-3);
}
constexpr Farad operator""_uF(long double value) noexcept {
    return Farad(value * 1e-6);
}
constexpr Farad operator""_uF(unsigned long long int value) noexcept {
    return Farad(value * 1e-6);
}
constexpr Farad operator""_nF(long double value) noexcept {
    return Farad(value * 1e-9);
}
constexpr Farad operator""_nF(unsigned long long int value) noexcept {
    return Farad(value * 1e-9);
}
constexpr Farad operator""_pF(long double value) noexcept {
    return Farad(value * 1e-12);
}
constexpr Farad operator""_pF(unsigned long long int value) noexcept {
    return Farad(value * 1e-12);
}
constexpr Farad operator""_fF(long double value) noexcept {
    return Farad(value * 1e-15);
}
constexpr Farad operator""_fF(unsigned long long int value) noexcept {
    return Farad(value * 1e-15);
}

constexpr Ampere operator""_A(long double value) noexcept {
    return Ampere(value);
}
constexpr Ampere operator""_A(unsigned long long int value) noexcept {
    return Ampere(value);
}
constexpr Ampere operator""_mA(long double value) noexcept {
    return Ampere(value * 1e-3);
}
constexpr Ampere operator""_mA(unsigned long long int value) noexcept {
    return Ampere(value * 1e-3);
}
constexpr Ampere operator""_uA(long double value) noexcept {
    return Ampere(value * 1e-6);
}
constexpr Ampere operator""_uA(unsigned long long int value) noexcept {
    return Ampere(value * 1e-6);
}
constexpr Ampere operator""_nA(long double value) noexcept {
    return Ampere(value * 1e-9);
}
constexpr Ampere operator""_nA(unsigned long long int value) noexcept {
    return Ampere(value * 1e-9);
}

constexpr Siemens operator""_S(long double value) noexcept {
    return Siemens(value);
}
constexpr Siemens operator""_S(unsigned long long int value) noexcept {
    return Siemens(value);
}
constexpr Siemens operator""_mS(long double value) noexcept {
    return Siemens(value * 1e-3);
}
constexpr Siemens operator""_mS(unsigned long long int value) noexcept {
    return Siemens(value * 1e-3);
}
constexpr Siemens operator""_uS(long double value) noexcept {
    return Siemens(value * 1e-6);
}
constexpr Siemens operator""_uS(unsigned long long int value) noexcept {
    return Siemens(value * 1e-6);
}
constexpr Siemens operator""_nS(long double value) noexcept {
    return Siemens(value * 1e-9);
}
constexpr Siemens operator""_nS(unsigned long long int value) noexcept {
    return Siemens(value * 1e-9);
}

constexpr Joule operator""_J(long double value) noexcept {
    return Joule(value);
}
constexpr Joule operator""_J(unsigned long long int value) noexcept {
    return Joule(value);
}
constexpr Joule operator""_mJ(long double value) noexcept {
    return Joule(value * 1e-3);
}
constexpr Joule operator""_mJ(unsigned long long int value) noexcept {
    return Joule(value * 1e-3);
}
constexpr Joule operator""_uJ(long double value) noexcept {
    return Joule(value * 1e-6);
}
constexpr Joule operator""_uJ(unsigned long long int value) noexcept {
    return Joule(value * 1e-6);
}
constexpr Joule operator""_nJ(long double value) noexcept {
    return Joule(value * 1e-9);
}
constexpr Joule operator""_nJ(unsigned long long int value) noexcept {
    return Joule(value * 1e-9);
}

constexpr Watt operator""_W(long double value) noexcept {
    return Watt(value);
}
constexpr Watt operator""_W(unsigned long long int value) noexcept {
    return Watt(value);
}
constexpr Watt operator""_mW(long double value) noexcept {
    return Watt(value * 1e-3);
}
constexpr Watt operator""_mW(unsigned long long int value) noexcept {
    return Watt(value * 1e-3);
}
constexpr Watt operator""_uW(long double value) noexcept {
    return Watt(value * 1e-6);
}
constexpr Watt operator""_uW(unsigned long long int value) noexcept {
    return Watt(value * 1e-6);
}
constexpr Watt operator""_nW(long double value) noexcept {
    return Watt(value * 1e-9);
}
constexpr Watt operator""_nW(unsigned long long int value) noexcept {
    return Watt(value * 1e-9);
}

constexpr DegreeC operator""_degC(long double value) noexcept {
    return DegreeC(value);
}
constexpr DegreeC operator""_degC(unsigned long long int value) noexcept {
    return DegreeC(value);
}

constexpr Kelvin operator""_K(long double value) noexcept {
    return Kelvin(value);
}
constexpr Kelvin operator""_K(unsigned long long int value) noexcept {
    return Kelvin(value);
}

constexpr Bits operator""_b(long double value) noexcept {
    return Bits(value);
}
constexpr Bits operator""_b(unsigned long long int value) noexcept {
    return Bits(value);
}
constexpr Bits operator""_Kb(long double value) noexcept {
    return Bits(value * 1e3);
}
constexpr Bits operator""_Kb(unsigned long long int value) noexcept {
    return Bits(value * 1e3);
}
constexpr Bits operator""_Mb(long double value) noexcept {
    return Bits(value * 1e6);
}
constexpr Bits operator""_Mb(unsigned long long int value) noexcept {
    return Bits(value * 1e6);
}
constexpr Bits operator""_Gb(long double value) noexcept {
    return Bits(value * 1e9);
}
constexpr Bits operator""_Gb(unsigned long long int value) noexcept {
    return Bits(value * 1e9);
}
constexpr Bits operator""_Tb(long double value) noexcept {
    return Bits(value * 1e12);
}
constexpr Bits operator""_Tb(unsigned long long int value) noexcept {
    return Bits(value * 1e12);
}

constexpr Bytes operator""_B(long double value) noexcept {
    return Bytes(value);
}
constexpr Bytes operator""_B(unsigned long long int value) noexcept {
    return Bytes(value);
}
constexpr Bytes operator""_KB(long double value) noexcept {
    return Bytes(value * 1e3);
}
constexpr Bytes operator""_KB(unsigned long long int value) noexcept {
    return Bytes(value * 1e3);
}
constexpr Bytes operator""_MB(long double value) noexcept {
    return Bytes(value * 1e6);
}
constexpr Bytes operator""_MB(unsigned long long int value) noexcept {
    return Bytes(value * 1e6);
}
constexpr Bytes operator""_GB(long double value) noexcept {
    return Bytes(value * 1e9);
}
constexpr Bytes operator""_GB(unsigned long long int value) noexcept {
    return Bytes(value * 1e9);
}
constexpr Bytes operator""_TB(long double value) noexcept {
    return Bytes(value * 1e12);
}
constexpr Bytes operator""_TB(unsigned long long int value) noexcept {
    return Bytes(value * 1e12);
}

} // namespace mse::unit

// Lets std::format print unit values the same way toString does
// [[fill]align][width][.precision][type]
template <typename... Ts>
struct std::formatter<mse::unit::Unit<Ts...>> {
    char fill = ' ';
    char align = '>';
    std::size_t width = 0;
    int precision = 3;
    std::chars_format numberFormat = std::chars_format::fixed;

    constexpr auto parse(std::format_parse_context& context) {
        auto it = context.begin();
        auto end = context.end();

        auto isAlign = [](char c) { return c == '<' || c == '>' || c == '^'; };
        auto isDigit = [](char c) { return c >= '0' && c <= '9'; };

        if (it != end && *it != '}' && it + 1 != end && isAlign(*(it + 1))) {
            fill = *it;
            align = *(it + 1);
            it += 2;
        } else if (it != end && isAlign(*it)) {
            align = *it;
            ++it;
        }

        if (it != end && isDigit(*it)) {
            if (*it == '0') {
                throw std::format_error("Unit format spec has no zero padding, use a fill like {:0>10}");
            }
            for (; it != end && isDigit(*it); ++it) {
                width = width * 10 + (*it - '0');
            }
        }

        if (it != end && *it == '.') {
            ++it;
            if (it == end || !isDigit(*it)) {
                throw std::format_error("Unit format precision needs digits after the dot");
            }
            precision = 0;
            for (; it != end && isDigit(*it); ++it) {
                precision = precision * 10 + (*it - '0');
            }
        }

        if (it != end && *it == 'f') {
            numberFormat = std::chars_format::fixed;
            ++it;
        } else if (it != end && *it == 'e') {
            numberFormat = std::chars_format::scientific;
            ++it;
        } else if (it != end && *it == 'g') {
            numberFormat = std::chars_format::general;
            ++it;
        }

        if (it != end && *it != '}') {
            throw std::format_error("Unit format spec is [[fill]align][width][.precision][f|e|g], like {:>12.2f}");
        }

        return it;
    }

    template <typename Context>
    auto format(const mse::unit::Unit<Ts...>& value, Context& context) const {
        std::string text = value.toString(precision, true, numberFormat);
        std::size_t padding = width > text.size() ? width - text.size() : 0;
        std::size_t before = align == '>' ? padding : align == '^' ? padding / 2 : 0;

        auto out = std::fill_n(context.out(), before, fill);
        out = std::ranges::copy(text, out).out;

        return std::fill_n(out, padding - before, fill);
    }
};

#endif
