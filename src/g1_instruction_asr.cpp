/**
 * Copyright (C) 2026 SpacemiT (Hangzhou) Technology Co. Ltd.
 * SPDX-License-Identifier: Apache-2.0
 * @file g1_instruction_asr.cpp
 * @brief Push-to-talk transcription on the simulation control host. No motion privileges.
 */
#include <alsa/asoundlib.h>
#include <arpa/inet.h>
#include <poll.h>
#include <sched.h>
#include <sys/socket.h>
#include <unistd.h>
#include <voicekit/core.hpp>
#include <yaml-cpp/yaml.h>

#include <chrono>
#include <cstdlib>
#include <iostream>
#include <memory>
#include <stdexcept>
#include <string>

namespace {
using Clock = std::chrono::steady_clock;

void Check(int err) {
    if (err < 0) throw std::runtime_error(snd_strerror(err));
}

bool Send(int fd, const std::string &line) {
    return send(fd, line.data(), line.size(), MSG_NOSIGNAL) == static_cast<ssize_t>(line.size());
}

// Bounded even if a peer sends the greeting one byte at a time.
bool Authorized(int fd, const std::string &token) {
    std::string data(token.size() + 1, '\0');
    const auto deadline = Clock::now() + std::chrono::seconds(1);
    size_t count = 0;
    while (count < data.size() && Clock::now() < deadline) {
        pollfd pfd{fd, POLLIN, 0};
        if (poll(&pfd, 1, 100) == 0) continue;
        const auto n = recv(fd, data.data() + count, data.size() - count, MSG_DONTWAIT);
        if (n <= 0) return false;
        count += n;
    }
    return data == token + "\n";
}

void Transcribe(int fd, const char *device, voicekit::Engine *asr) {
    snd_pcm_t *raw = nullptr;
    Check(snd_pcm_open(&raw, device, SND_PCM_STREAM_CAPTURE, SND_PCM_NONBLOCK));
    std::unique_ptr<snd_pcm_t, decltype(&snd_pcm_close)> mic(raw, snd_pcm_close);
    Check(snd_pcm_set_params(raw, SND_PCM_FORMAT_S16_LE, SND_PCM_ACCESS_RW_INTERLEAVED, 1, 16000, 1, 80000));
    Check(snd_pcm_start(raw));
    if (!Send(fd, "ready\n")) return;
    voicekit::Audio audio;
    const auto deadline = Clock::now() + std::chrono::seconds(8);
    while (Clock::now() < deadline && audio.samples.size() < 8 * 16000) {
        pollfd pfd{fd, POLLIN, 0};
        const int event = poll(&pfd, 1, 10);
        if (event < 0) return;
        if (event) {
            char action;
            if (recv(fd, &action, 1, MSG_DONTWAIT) != 1 || action != 'E') return;
            mic.reset();
            // Only a deliberate release submits audio. EOF, timeout and overrun discard it.
            const auto text = audio.samples.size() < 4000 ? "" : asr->recognize(audio).at("text").get<std::string>();
            Send(fd, voicekit::Json{{"text", text}}.dump() + "\n");
            return;
        }
        int16_t block[640];
        const auto n = snd_pcm_readi(raw, block, 640);
        if (n == -EAGAIN) continue;
        Check(n);
        for (int i = 0; i < n; ++i) audio.samples.push_back(block[i] / 32768.f);
    }
}

in_addr Address(const std::string &ip) {
    in_addr result{};
    if (inet_pton(AF_INET, ip.c_str(), &result) != 1 || result.s_addr == INADDR_ANY)
        throw std::runtime_error("expected a specific local or private network IPv4 address");
    return result;
}
} // namespace

int main(int argc, char **argv) try {
    if (argc < 3 || argc > 5 || std::string(argv[1]) != "--sim")
        throw std::runtime_error("usage: g1_instruction_asr --sim g1.yaml [ALSA_DEVICE [MODEL_DIR]]");
    const auto cfg = YAML::LoadFile(argv[2]);
    const auto network = cfg["transport"];
    const bool udp = network["type"].as<std::string>() == "udp";
    const auto peer = Address(udp ? network["udp"]["hmi_ip"].as<std::string>() : "127.0.0.1");
    sockaddr_in address{};
    address.sin_family = AF_INET;
    address.sin_addr = Address(udp ? network["udp"]["control_ip"].as<std::string>() : "127.0.0.1");
    const auto port = cfg["operator_service"]["instruction_asr_port"].as<uint16_t>();
    if (!port) throw std::runtime_error("missing instruction_asr_port");
    address.sin_port = htons(port);
    const char *token = std::getenv("HUMANOID_ASR_TOKEN");
    if (!token || std::string(token).size() < 32 || std::string(token).size() > 128)
        throw std::runtime_error("set a shared HUMANOID_ASR_TOKEN (32-128 characters)");
    // This K3 split simulation has the driver on the PC. Keep CPU 2 and 4-7 for the control loop and SONIC.
    cpu_set_t cores;
    CPU_ZERO(&cores);
    CPU_SET(1, &cores);
    CPU_SET(3, &cores);
    if (sched_setaffinity(0, sizeof(cores), &cores)) throw std::runtime_error("cannot select CPUs 1,3");
    voicekit::Json options = {{"model", "sensevoice"}, {"provider", "cpu"}, {"language", "zh"}, {"threads", 2}};
    if (argc == 5) options["model_dir"] = argv[4];
    voicekit::Engine asr("asr", options);
    const int listener = socket(AF_INET, SOCK_STREAM | SOCK_CLOEXEC, 0);
    const int yes = 1;
    if (listener < 0 || setsockopt(listener, SOL_SOCKET, SO_REUSEADDR, &yes, sizeof(yes)) ||
        bind(listener, reinterpret_cast<sockaddr *>(&address), sizeof(address)) || listen(listener, 1))
        throw std::runtime_error("cannot listen on the simulation control IP");
    std::cerr << "SenseVoice ready on port " << port << " (CPU 1,3)\n";
    while (true) {
        sockaddr_in client{};
        socklen_t size = sizeof(client);
        int fd = accept(listener, reinterpret_cast<sockaddr *>(&client), &size);
        if (fd < 0) {
            if (errno == EINTR) continue;
            throw std::runtime_error("accept failed");
        }
        try {
            if (client.sin_addr.s_addr == peer.s_addr && Authorized(fd, token))
                Transcribe(fd, argc >= 4 ? argv[3] : "plughw:CARD=Device,DEV=0", &asr);
        } catch (const std::exception &e) {
            std::cerr << "Transcription failed: " << e.what() << '\n';
        }
        close(fd);
    }
} catch (const std::exception &e) {
    std::cerr << e.what() << '\n';
    return 1;
}
