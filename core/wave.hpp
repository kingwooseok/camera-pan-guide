#pragma once
#include <algorithm>
#include <cmath>
#include <cstdint>
#include <fstream>
#include <stdexcept>
#include <string>
#include <vector>

class waveHeader {
public:
    int32_t chunkID, chunkSize, Format, subChunkID, subChunk1size;
    int16_t audioFormat, numChannels;
    int32_t sampleRate, byteRate;
    int16_t blockAlign, bitsPerSample;
    int32_t subChunk2ID, subChunk2size;
};
static_assert(sizeof(waveHeader) == 44);

// PCM 헤더와 두 채널의 코사인파를 저장한다. 양 끝의 진폭을 줄여 클릭음을 억제한다.
inline void write_wave(const std::string& path, double frequency, double duration) {
    if (!std::isfinite(frequency) || frequency < 40 || frequency > 4000 ||
        !std::isfinite(duration) || duration < .02 || duration > 2)
        throw std::invalid_argument("invalid cue frequency or duration");
    waveHeader myHeader{};
    myHeader.chunkID = 0x46464952; myHeader.Format = 0x45564157;
    myHeader.subChunkID = 0x20746d66; myHeader.subChunk1size = 16;
    myHeader.audioFormat = 1; myHeader.numChannels = 2;
    myHeader.sampleRate = 16000; myHeader.bitsPerSample = 16;
    myHeader.blockAlign = 4; myHeader.byteRate = 64000;
    myHeader.subChunk2ID = 0x61746164;
    const int n = static_cast<int>(myHeader.sampleRate * duration);
    std::vector<int16_t> data(n * myHeader.numChannels);
    const double dt = 1.0 / myHeader.sampleRate;
    const double f1 = frequency, f2 = frequency, A = 10000.0;
    for (int i = 0; i < n; i++) {
        const double t = i * dt;
        const double envelope = std::min({1.0, i / 128.0, (n - 1 - i) / 128.0});
        const auto leftdata = static_cast<int16_t>(A * envelope * cos(2.0 * 3.141592 * f1 * t));
        const auto rightdata = static_cast<int16_t>(A * envelope * cos(2.0 * 3.141592 * f2 * t));
        data[i * 2] = leftdata;
        data[i * 2 + 1] = rightdata;
    }
    myHeader.subChunk2size = sizeof(int16_t) * n * myHeader.numChannels;
    myHeader.chunkSize = 36 + myHeader.subChunk2size;
    std::ofstream mywave(path, std::ios::binary | std::ios::out);
    mywave.write(reinterpret_cast<char*>(&myHeader), sizeof(waveHeader));
    mywave.write(reinterpret_cast<char*>(data.data()), myHeader.subChunk2size);
    if (!mywave) throw std::runtime_error("could not save cue");
}
