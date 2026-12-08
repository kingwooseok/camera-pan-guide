#pragma once
#include <Eigen/Dense>
#include <cmath>
#include <stdexcept>
#include <vector>
using Eigen::Matrix2d;
using Eigen::Vector2d;

inline void validate_samples(const std::vector<double>& x, const std::vector<double>& y) {
    if (x.size() < 2 || x.size() != y.size())
        throw std::invalid_argument("two or more matching samples are required");
    for (size_t i = 0; i < x.size(); ++i)
        if (!std::isfinite(x[i]) || !std::isfinite(y[i]) || (i && x[i] <= x[i - 1]))
            throw std::invalid_argument("timestamps must increase and values must be finite");
}

// 각 구간의 중간 속도와 실제 측정 간격을 곱해 누적 각도를 구한다.
inline std::vector<double> integrate(const std::vector<double>& t, const std::vector<double>& speed) {
    std::vector<double> angle(t.size(), 0);
    double xbar = 0.0;
    for (size_t i = 1; i < t.size(); ++i) {
        const double dt = t[i] - t[i - 1];
        const double midpoint = (speed[i - 1] + speed[i]) / 2.0;
        xbar += midpoint * dt;
        angle[i] = xbar;
    }
    return angle;
}

// 양쪽 측정값의 차이를 시각 차이로 나눈다. 끝점은 단측 차분을 쓴다.
inline std::vector<double> differentiate(const std::vector<double>& t, const std::vector<double>& f) {
    std::vector<double> result(t.size());
    for (size_t i = 0; i < t.size(); ++i) {
        const size_t left = i ? i - 1 : 0;
        const size_t right = i + 1 < t.size() ? i + 1 : i;
        if (i && i + 1 < t.size()) {
            const double h0 = t[i] - t[left], h1 = t[right] - t[i];
            result[i] = (h1 * (f[i] - f[left]) / h0 + h0 * (f[right] - f[i]) / h1) / (h0 + h1);
        } else result[i] = (f[right] - f[left]) / (t[right] - t[left]);
    }
    return result;
}

// y = at + b의 정규방정식을 2×2 행렬로 풀어 [a, b]를 반환한다.
inline Vector2d line_fit(const std::vector<double>& times, const std::vector<double>& y) {
    const int N = static_cast<int>(times.size());
    std::vector<double> x(N);
    double Nx = 0, Ny = 0, Nxx = 0, Nxy = 0;
    for (int i = 0; i < N; ++i) {
        x[i] = times[i] - times[0];
        Nx += x[i]; Ny += y[i];
        Nxx += x[i] * x[i]; Nxy += x[i] * y[i];
    }
    Matrix2d A;
    A << Nx, N, Nxx, Nx;
    const Vector2d B(Ny, Nxy);
    if (!A.fullPivLu().isInvertible())
        throw std::invalid_argument("line fit has no unique solution");
    const Vector2d C = A.inverse() * B;
    return Vector2d(C[0], C[1] - C[0] * times[0]);
}
