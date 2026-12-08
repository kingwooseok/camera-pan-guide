#pragma once
#include "numerics.hpp"
#include <nlohmann/json.hpp>
#include <algorithm>
#include <limits>
using nlohmann::json;

// 선형으로 이어지는 속도 구간을 목표·허용 범위 경계에서 나눠 시간 가중 지표를 구한다.
inline json metrics(const std::vector<double>& t, const std::vector<double>& speed, double target) {
    double duration = 0, absolute_error = 0, in_band = 0;
    for (size_t i = 1; i < t.size(); ++i) {
        const double dt = t[i] - t[i - 1], a = speed[i - 1], b = speed[i];
        if (dt > .25000001 || !std::isfinite(a) || !std::isfinite(b)) continue;
        std::vector<double> cuts{0, 1};
        if (std::abs(b - a) > 1e-12)
            for (double boundary : {target * .8, target, target * 1.2}) {
                const double fraction = (boundary - a) / (b - a);
                if (fraction > 0 && fraction < 1) cuts.push_back(fraction);
            }
        std::sort(cuts.begin(), cuts.end());
        for (size_t j = 1; j < cuts.size(); ++j) {
            const double left = a + (b - a) * cuts[j - 1], right = a + (b - a) * cuts[j];
            const double time = (cuts[j] - cuts[j - 1]) * dt;
            absolute_error += (std::abs(left - target) + std::abs(right - target)) * .5 * time;
            const double midpoint = (left + right) * .5;
            if (midpoint >= target * .8 - 1e-9 && midpoint <= target * 1.2 + 1e-9) in_band += time;
        }
        duration += dt;
    }
    return {{"observed_duration", duration}, {"mae", duration ? json(absolute_error / duration) : json(nullptr)},
            {"in_band_percent", duration ? json(in_band / duration * 100) : json(nullptr)}};
}

// 공백으로 나눈 구간 안에서만 적분·최소제곱·미분을 계산한다.
inline json analyze_series(const std::vector<double>& t, const std::vector<double>& speed, double target, double duration) {
    const size_t N = t.size();
    const double missing = std::numeric_limits<double>::quiet_NaN();
    std::vector<double> angle(N, 0), fitted(N, missing), acceleration(N, missing), difference(N, missing);
    std::vector<std::pair<size_t, size_t>> blocks;
    size_t start = 0;
    for (size_t i = 1; i <= N; ++i) {
        if (i == N || t[i] - t[i - 1] > .25000001) {
            blocks.emplace_back(start, i); start = i;
        }
    }
    double accumulated = 0;
    for (const auto& [begin, end] : blocks) {
        angle[begin] = accumulated;
        if (end - begin < 2) continue;
        const std::vector<double> x(t.begin() + begin, t.begin() + end);
        const std::vector<double> y(speed.begin() + begin, speed.begin() + end);
        const auto local = integrate(x, y);
        for (size_t i = begin; i < end; ++i) angle[i] = accumulated + local[i - begin];
        accumulated = angle[end - 1];
    }
    json windows = json::array();
    for (double window : {.2, .5, 1.0}) {
        std::vector<double> fit(N, missing);
        for (const auto& [begin, end] : blocks) {
            for (size_t i = begin; i < end; ++i) {
                auto left = std::lower_bound(t.begin() + begin, t.begin() + end, t[i] - window / 2 - 1e-9);
                auto right = std::upper_bound(t.begin() + begin, t.begin() + end, t[i] + window / 2 + 1e-9);
                if (right - left < 3 || *(right - 1) - *left < .02) continue;
                const size_t l = left - t.begin(), r = right - t.begin();
                fit[i] = line_fit(std::vector<double>(left, right),
                                  std::vector<double>(angle.begin() + l, angle.begin() + r))[0];
            }
        }
        auto m = metrics(t, fit, target); m["window"] = window;
        windows.push_back(m);
        if (window == .5) fitted = fit;
    }
    for (const auto& [begin, end] : blocks) {
        if (end - begin < 2) continue;
        const auto velocity = differentiate(std::vector<double>(t.begin() + begin, t.begin() + end),
                                           std::vector<double>(angle.begin() + begin, angle.begin() + end));
        std::copy(velocity.begin(), velocity.end(), difference.begin() + begin);
        const auto d = differentiate(std::vector<double>(t.begin() + begin, t.begin() + end),
                                    std::vector<double>(fitted.begin() + begin, fitted.begin() + end));
        std::copy(d.begin(), d.end(), acceleration.begin() + begin);
    }
    json points = json::array();
    for (size_t i = 0; i < N; ++i)
        points.push_back({{"t", t[i]}, {"speed", speed[i]}, {"angle", angle[i]},
            {"difference", std::isfinite(difference[i]) ? json(difference[i]) : json(nullptr)},
            {"fit", std::isfinite(fitted[i]) ? json(fitted[i]) : json(nullptr)},
            {"acceleration", std::isfinite(acceleration[i]) ? json(acceleration[i]) : json(nullptr)},
            {"break_before", i > 0 && t[i] - t[i - 1] > .25000001}});
    auto result = metrics(t, speed, target);
    result["angle"] = accumulated;
    result["coverage_percent"] = std::min(100.0, result["observed_duration"].get<double>() / duration * 100);
    result["gap_count"] = blocks.size() - 1;
    result["points"] = points; result["windows"] = windows; result["target_speed"] = target;
    // 방법 비교는 두 계산이 모두 가능한 같은 시각 구간으로 맞춘다.
    auto common_difference = difference, common_fitted = fitted;
    for (size_t i = 0; i < N; ++i)
        if (!std::isfinite(difference[i]) || !std::isfinite(fitted[i]))
            common_difference[i] = common_fitted[i] = missing;
    auto direct = metrics(t, common_difference, target); direct["method"] = "difference";
    auto smooth = metrics(t, common_fitted, target); smooth["method"] = "least_squares";
    result["methods"] = json::array({direct, smooth});
    return result;
}
