/**
 * Copyright (C) 2026 SpacemiT (Hangzhou) Technology Co. Ltd.
 * SPDX-License-Identifier: Apache-2.0
 * @file test_switch_client.cpp
 * @brief Exercise live policy selection through an isolated simulation operator service.
 */
#include <chrono>
#include <algorithm>
#include <cmath>
#include <filesystem>  // NOLINT(build/c++17)
#include <functional>
#include <iostream>
#include <stdexcept>
#include <string>
#include <sstream>
#include <thread>
#include <vector>

#include <yaml-cpp/yaml.h>
#include "operator_client.h"
#include "simulation_monitor.h"

namespace {
using Clock = std::chrono::steady_clock;
SimulationMonitor *monitor = nullptr;
void Check(const operator_service::Reply &reply) {
    if (!reply.ok) throw std::runtime_error(reply.code + ": " + reply.message);
}
void Wait(operator_service::Client &client, double seconds,
        const std::function<bool(const operator_service::Status &)> &done = {},
        const std::function<void()> &tick = {}) {
    const auto start = Clock::now();
    auto renewed = start - std::chrono::seconds(1);
    do {
        const auto status = client.LatestStatus();
        if (monitor) monitor->Poll(status.policy, status.interaction_phase);
        if (!client.Connected()) throw std::runtime_error("operator connection lost");
        if (status.age_ms > 2000) throw std::runtime_error("control status stopped updating");
        if (status.fault.latched) throw std::runtime_error(status.fault.source + "/" +
            status.fault.code + ": " + status.fault.detail);
        if (done && done(status)) return;
        if (tick) tick();
        if (status.owns_control && Clock::now() - renewed > std::chrono::milliseconds(150)) {
            Check(client.RenewControl());
            renewed = Clock::now();
        }
        std::this_thread::sleep_for(std::chrono::milliseconds(10));
    } while (std::chrono::duration<double>(Clock::now() - start).count() < seconds);
    if (done) throw std::runtime_error("simulation condition timed out");
}
// The planner that carries out an action of the active policy; empty when a motion file plays.
std::string ActionPlanner(const operator_service::Client &client, const std::string &action) {
    const auto active = client.LatestStatus().policy;
    for (const auto &policy : client.Policies()) {
        if (policy.name != active) continue;
        for (const auto &entry : policy.actions)
            if (entry.key == action) return entry.planner;
    }
    return {};
}
}  // namespace

int main(int argc, char **argv) {
    if (argc < 3) return 2;
    try {
        const auto config = YAML::LoadFile(argv[1]);
        if (config["driver"]["backend"].as<std::string>() != "mujoco")
            throw std::runtime_error("this test requires an explicit MuJoCo configuration");
        const double handoff_timeout = config["hmi"]["request_timeout"].as<double>() + 1;
        auto connection = operator_service::Client::ReadConnectionFile(argv[2]);
        if (connection.endpoint.rfind("ws://127.0.0.1:", 0) != 0)
            throw std::runtime_error("this test only connects to its loopback simulation");
        connection.name = "simulation-test";
        operator_service::Client client;
        std::string error;
        if (!client.Connect(connection, &error)) throw std::runtime_error(error);
        // The kitchen can still be loading when the HMI comes online. Wait for the driver too.
        Wait(client, 20, [](const auto &s) { return s.online && s.hmi_connected && s.environment == "sim"; });
        // The driver reports its MuJoCo backend and the operator catalog then
        // lists exactly the modes that simulation enables.
        std::vector<std::string> expected;
        const auto definitions = config["rl_policy"]["onnx_infer"]["policies"];
        for (const auto &entry : config["rl_policy"]["onnx_infer"]["policy_names"]) {
            const auto name = entry.as<std::string>();
            const auto enabled = definitions[name]["enabled_in"];
            bool listed = !enabled;
            if (enabled) {
                for (const auto &environment : enabled) listed = listed || environment.as<std::string>() == "sim";
            }
            if (listed) expected.push_back(name);
        }
        Wait(client, 5, [&](const auto &s) {
            if (s.environment != "sim") return false;
            std::vector<std::string> listed;
            for (const auto &policy : client.Policies()) listed.push_back(policy.name);
            return listed == expected;
        });
        SimulationMonitor observer(config,
            (std::filesystem::path(argv[1]).parent_path() / "simulation_state.csv").string());
        monitor = &observer;
        Check(client.AcquireControl());
        const auto state = [&](const std::string &name) {
            Check(client.RequestState(name));
            Wait(client, 10, [&](const auto &s) { return s.state == name; });
        };
        state("DAMP");
        Wait(client, 2);
        state("HOME");
        Wait(client, 4.5);
        state("ZERO");
        Wait(client, 8, [](const auto &s) { return s.zero_ready; });
        state("RL");
        Wait(client, 5);
        for (int index = 3; index < argc; ++index) {
            observer.SetStep(index - 3);
            const std::string target = argv[index];
            if (target == "preset:fast" || target == "preset:slow") {
                Check(client.SetTeleopPreset(target.substr(7)));
                continue;
            }
            // Keep the stick held across adjacent drive steps.
            const bool drive = target.rfind("drive:", 0) == 0;
            const bool stick = drive || target.rfind("stick:", 0) == 0;
            if (stick || target.rfind("velocity:", 0) == 0) {
                auto parameters = target.substr(stick ? 6 : 9);
                std::replace(parameters.begin(), parameters.end(), ',', ' ');
                std::istringstream values(parameters);
                operator_service::Velocity velocity;
                double seconds = 0;
                if (!(values >> velocity.vx >> velocity.vy >> velocity.wz >> seconds) ||
                    !std::isfinite(seconds) || seconds <= 0 || seconds > 60)
                    throw std::runtime_error("velocity step requires vx,vy,wz,seconds (0 < seconds <= 60)");
                const auto before = observer.State();
                const double start_yaw = observer.Yaw();
                auto refreshed = Clock::now() - std::chrono::seconds(1);
                Wait(client, seconds, {}, [&] {
                    if (Clock::now() - refreshed >= std::chrono::milliseconds(50)) {
                        Check(stick ? client.SetTeleopInput(velocity) : client.SetVelocity(velocity));
                        refreshed = Clock::now();
                    }
                });
                if (!drive) Check(stick ? client.SetTeleopInput({}) : client.SetVelocity({}));
                const auto after = observer.State();
                const double x = after.base_pos[0] - before.base_pos[0];
                const double y = after.base_pos[1] - before.base_pos[1];
                const double yaw = before.rpy[2];
                const double forward = std::cos(yaw) * x + std::sin(yaw) * y;
                const double lateral = -std::sin(yaw) * x + std::cos(yaw) * y;
                const double turn = observer.Yaw() - start_yaw;
                std::cout << "MOTION " << target << " dx=" << forward << " dy=" << lateral
                    << " dyaw=" << turn << " height=" << after.base_pos[2] << std::endl;
                if (drive) {
                    if (after.base_pos[2] < 0.5 || client.LatestStatus().state != "RL")
                        throw std::runtime_error("continuous driving left upright RL");
                    continue;
                }
                if (after.base_pos[2] < 0.5 ||
                    (velocity.vx != 0 && forward * velocity.vx < 0.1 * seconds * velocity.vx * velocity.vx) ||
                    (velocity.vy != 0 && lateral * velocity.vy < 0.1 * seconds * velocity.vy * velocity.vy) ||
                    (velocity.wz != 0 && turn * velocity.wz < 0.1 * seconds * velocity.wz * velocity.wz))
                    throw std::runtime_error("velocity command did not produce motion in the requested direction");
                Wait(client, 3);
                std::cout << "PASS motion and stop -> " << client.LatestStatus().policy << std::endl;
                continue;
            }
            if (target == "idle" || target == "finished") {
                const auto mode = client.LatestStatus().policy;
                Wait(client, target == "finished" ? 290 : 1, [&](const auto &s) {
                    if (s.policy != mode || s.state != "RL") throw std::runtime_error("action changed mode/FSM");
                    if (s.interaction_phase == "REJECTED") throw std::runtime_error("action was rejected");
                    return s.interaction_phase == (target == "idle" ? "IDLE" : "FINISHED");
                });
                Wait(client, 3);
                const auto s = client.LatestStatus();
                if (s.policy != mode || (s.interaction_phase != "IDLE" && s.interaction_phase != "FINISHED"))
                    throw std::runtime_error("standby restarted an action without a request");
                std::cout << "PASS " << target << " -> " << mode << std::endl;
                continue;
            }
            if (target == "cancel" && !client.LatestStatus().planner.Engaged()) {
                Check(client.CancelInteraction());
                Wait(client, 8, [](const auto &s) { return s.interaction_phase == "FINISHED"; });
                std::cout << "PASS cancel -> " << client.LatestStatus().policy << std::endl;
                continue;
            }
            const auto action = target.rfind("action:", 0) == 0 ? target.substr(7) : std::string();
            const auto action_planner = ActionPlanner(client, action);
            if (target == "reference" || (!action.empty() && action_planner.empty())) {
                Check(target == "reference" ? client.StartReference() : client.StartInteraction(action));
                if (target != "reference") {
                    Wait(client, 10, [](const auto &s) {
                        if (s.interaction_phase == "REJECTED") throw std::runtime_error("action was rejected");
                        return s.interaction_phase == "PLAYING" || s.interaction_phase == "BLEND_IN" ||
                            s.interaction_phase == "HOLDING";
                    });
                }
                // Let the caller test cancellation during blend-in without an artificial two-second delay.
                if (index + 1 == argc || std::string(argv[index + 1]) != "cancel") Wait(client, 2);
                std::cout << "PASS playback -> " << target << std::endl;
                continue;
            }
            if (target.rfind("planner:", 0) == 0 || !action_planner.empty()) {
                const auto split = action.empty() ? target.find(':', 8) : std::string::npos;
                const auto name = !action.empty() ? action_planner :
                    target.substr(8, split == std::string::npos ? split : split - 8);
                const auto argument = split == std::string::npos ? std::string() : target.substr(split + 1);
                const auto reply = action.empty() ? client.StartPlanner(name, argument) :
                    client.StartInteraction(action);
                Check(reply);
                // The model loads and warms up in the background while the tracker holds standby.
                Wait(client, 180, [&](const auto &s) {
                    if (s.state != "RL") throw std::runtime_error("planner start left RL");
                    if (s.request.sequence == reply.request.sequence && s.request.phase != "accepted" &&
                        s.request.phase != "completed")
                        throw std::runtime_error("planner request " + s.request.phase + ": " + s.request.message);
                    if (s.planner.phase == "FAILED") throw std::runtime_error("planner failed: " + s.planner.detail);
                    if (s.planner.name != name || s.planner.phase != "RUNNING") return false;
                    // An action follows a reference, so this start must have received one.
                    if (!action.empty())
                        return s.request.sequence == reply.request.sequence && s.request.phase == "completed" &&
                            s.planner.plan_count > 0;
                    if (split == std::string::npos) return true;
                    // A goal already satisfied in simulation can return to standby before the first chunk.
                    if (!argument.empty() && s.request.sequence == reply.request.sequence + 1 &&
                        s.request.phase == "completed" && s.planner.accepted && s.planner.preset_argument.empty() &&
                        s.planner.detail.rfind("仿真目标已达到", 0) == 0) {
                        std::cout << "PASS simulation goal -> " << argument << std::endl;
                        return true;
                    }
                    return s.request.sequence == reply.request.sequence && s.request.phase == "completed" &&
                        s.planner.preset_argument == argument &&
                        (argument.empty() ? s.planner.plan_count == 0 : s.planner.plan_count > 0);
                });
                // An explicit command can be replaced or stopped on the first accepted chunk.
                if (split == std::string::npos) Wait(client, 3);
                if (observer.State().base_pos[2] < 0.5) throw std::runtime_error("robot fell after planner start");
                std::cout << "PASS planner running -> " << name << std::endl;
                continue;
            }
            if (target == "planner_stop" || target == "cancel") {
                Check(target == "cancel" ? client.CancelInteraction() : client.StopPlanner());
                Wait(client, 30, [](const auto &s) {
                    if (s.state != "RL") throw std::runtime_error("planner stop left RL");
                    if (s.planner.phase == "FAILED") throw std::runtime_error("planner failed: " + s.planner.detail);
                    return !s.planner.Engaged();
                });
                Wait(client, 3);
                if (observer.State().base_pos[2] < 0.5) throw std::runtime_error("robot fell after planner stop");
                std::cout << "PASS planner stopped -> " << client.LatestStatus().policy << std::endl;
                continue;
            }
            if (target.rfind("wait:", 0) == 0) {
                const double seconds = std::stod(target.substr(5));
                if (!std::isfinite(seconds) || seconds < 0 || seconds > 300)
                    throw std::runtime_error("wait must be between 0 and 300 seconds");
                Wait(client, seconds);
                std::cout << "PASS hold -> " << client.LatestStatus().policy << std::endl;
                continue;
            }
            Check(client.SelectPolicy(target));
            Wait(client, handoff_timeout, [&](const auto &s) {
                if (s.state != "RL") throw std::runtime_error("live switch left RL");
                if (s.request.phase == "failed" || s.request.phase == "rejected" || s.request.phase == "expired")
                    throw std::runtime_error(s.request.message);
                return s.policy == target && s.request.phase == "completed";
            });
            Wait(client, 5);
            std::cout << "PASS live switch -> " << target << std::endl;
        }
        state("POWER_OFF");
        Check(client.ReleaseControl());
        return 0;
    } catch (const std::exception &error) {
        std::cerr << error.what() << '\n';
        return 1;
    }
}
