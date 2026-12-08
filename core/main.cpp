#include "numerics.hpp"
#include "wave.hpp"
#include "series.hpp"
#include <nlohmann/json.hpp>
#include <iostream>
using nlohmann::json;

int main() {
    try {
        json input; std::cin >> input;
        const auto operation = input.at("operation").get<std::string>();
        json result;
        if (operation == "wav") {
            write_wave(input.at("path"), input.at("frequency"), input.at("duration"));
            result = {{"ok", true}};
        } else {
            const auto x = input.at("times").get<std::vector<double>>();
            const auto y = input.at("values").get<std::vector<double>>();
            validate_samples(x, y);
            if (operation == "series") result = analyze_series(x, y, input.at("target"), input.at("duration"));
            else if (operation == "integrate") result = integrate(x, y);
            else if (operation == "differentiate") result = differentiate(x, y);
            else if (operation == "fit") {
                auto C = line_fit(x, y);
                result = {{"slope", C[0]}, {"intercept", C[1]}};
            } else throw std::invalid_argument("unknown operation");
        }
        std::cout << result.dump() << '\n';
        return 0;
    } catch (const std::exception& error) {
        std::cerr << error.what() << '\n';
        return 1;
    }
}
