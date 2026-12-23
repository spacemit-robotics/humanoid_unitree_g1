/**
 * Copyright (C) 2026 SpacemiT (Hangzhou) Technology Co. Ltd.
 * SPDX-License-Identifier: Apache-2.0
 *
 * @file test_seat.cpp
 * @brief Verify seat selection with synthetic feedback and passive drift in MuJoCo.
 */

#include <array>
#include <chrono>
#include <cmath>
#include <cstdint>
#include <iostream>
#include <limits>
#include <memory>
#include <stdexcept>
#include <string>
#include <thread>
#include <vector>

#include <mujoco/mujoco.h>
#include <yaml-cpp/yaml.h>

#include "behavior_manager.h"

namespace {
// No device manager, transport or motor commands. Exercise the driver-reported REAL path in memory.
void TestStartup(const std::string &root, bool suspended, int interrupt = 0) {
    using State = behavior_manager::StateName;
    behavior_manager::BehaviorManagerClass manager(root + "/config/g1.yaml");
    manager.Init();
    auto sensor = robot_base::RobotData::Create(29);
    sensor.environment = robot_base::RuntimeEnvironment::REAL;
    auto tick = [&](int key, uint32_t sequence = 0) {
        robot_base::Command command;
        command.key = key;
        command.seat_request_sequence = sequence;
        sensor.time += 0.002;
        manager.SetSensorData(sensor);
        manager.SetCommand(command);
        manager.Step(0.002f, 0.02f);
        if (manager.CurrentFault().latched || manager.GetOutput().enable != (manager.CurrentState() != State::POWER_OFF))
            throw std::runtime_error("unexpected fault or actuation");
    };
    auto step = [&](int key, State expected, uint32_t sequence = 0) {
        tick(key, sequence);
        if (manager.CurrentState() != expected) throw std::runtime_error("unexpected seat state");
    };
    auto expectPitchFault = [&](double pitch) {
        sensor.rpy[1] = pitch;
        sensor.time += 0.002;
        manager.SetSensorData(sensor);
        manager.SetCommand({});
        manager.Step(0.002f, 0.02f);
        if (manager.CurrentState() != State::SAFETY || !manager.CurrentFault().latched ||
            manager.CurrentFault().code != robot_base::FaultCode::LIMIT_EXCEEDED)
            throw std::runtime_error("seated damping lost active attitude protection");
    };
    auto waitReady = [&](State state) {
        const auto deadline = std::chrono::steady_clock::now() + std::chrono::seconds(5);
        while (!manager.SeatReady() && std::chrono::steady_clock::now() < deadline) {
            std::this_thread::sleep_for(std::chrono::milliseconds(1));
            step(0, state);
        }
        if (!manager.SeatReady()) throw std::runtime_error("seat control unavailable after policy reload");
    };
    step(0, State::POWER_OFF);
    if (manager.SeatedStartup()) throw std::runtime_error("expected suspended startup by default");
    if (suspended) {
        step(1, State::DAMP);
        step(4, State::HOME);
        auto track = [&](State state, int cycles) {
            for (int i = 0; i < cycles; ++i) {
                sensor.joint_pos = manager.GetOutput().target_pos;
                step(0, state);
            }
        };
        track(State::HOME, 2200);
        step(2, State::ZERO);
        track(State::ZERO, 1300);
        step(3, State::RL);
        for (int i = 0; i < 210; ++i) step(0, State::RL);
        step(robot_base::kCommandSitDown, State::HOME);
        if (!manager.SeatedStartup()) throw std::runtime_error("return did not select seat controls");
        step(2, State::HOME);  // Early request must not run later.
        if (interrupt) {
            track(State::HOME, 800);
            step(interrupt, interrupt == 1 ? State::DAMP : State::POWER_OFF);
            if (manager.SeatedStartup()) throw std::runtime_error("interrupted return changed startup");
            // Straight legs would be rejected by seated HOME. Exercise both
            // original states to verify the objects were restored with the flag.
            if (interrupt == -1) step(1, State::DAMP);
            sensor.joint_pos.assign(29, 0);
            const auto deadline = std::chrono::steady_clock::now() + std::chrono::seconds(5);
            while (manager.CurrentState() == State::DAMP && std::chrono::steady_clock::now() < deadline) {
                std::this_thread::sleep_for(std::chrono::milliseconds(1));
                tick(4);
            }
            track(State::HOME, 2200);
            step(2, State::ZERO);
            track(State::ZERO, 1300);
            if (!manager.IsZeroReady()) throw std::runtime_error("suspended ZERO was not restored");
            return;
        }
        track(State::HOME, 3300);
        waitReady(State::HOME);
        step(2, State::ZERO);
        step(1, State::DAMP);
        if (!manager.SeatedStartup()) throw std::runtime_error("lost completed return");
        expectPitchFault(-0.71);  // DAMP from ZERO must not inherit the manual adjustment range.
        return;
    }
    step(robot_base::kCommandSeatedStartup, State::POWER_OFF);
    if (!manager.SeatedStartup()) throw std::runtime_error("seat selection failed");
    // Readiness is also queried directly by SDK clients between control ticks.
    step(0, State::POWER_OFF);
    if (!manager.SeatReady()) throw std::runtime_error("healthy seat feedback rejected");
    // The first copy of a cancelled request may arrive after its release.
    step(0, State::POWER_OFF, UINT32_MAX);
    step(1, State::POWER_OFF, UINT32_MAX);
    manager.ObserveSeatRelease(1);  // Same receive batch, across counter wrap.
    step(1, State::POWER_OFF, 1);
    step(1, State::POWER_OFF, UINT32_MAX);
    if (!manager.SeatReady()) throw std::runtime_error("late copies blocked a fresh request");
    auto wrong = robot_base::RobotData::Create(28);
    wrong.environment = sensor.environment;
    manager.SetSensorData(wrong);
    if (manager.SeatReady()) throw std::runtime_error("accepted feedback for another joint layout");
    auto invalid = sensor;
    invalid.joint_pos[0] = std::numeric_limits<double>::quiet_NaN();
    manager.SetSensorData(invalid);
    if (manager.SeatReady()) throw std::runtime_error("accepted invalid joint position");
    manager.SetSensorData(sensor);
    robot_base::FaultStatus fault;
    fault.active = true;
    manager.SetSensorFault(fault);
    if (manager.SeatReady()) throw std::runtime_error("ignored pending sensor fault");
    manager.SetSensorFault({});
    step(0, State::POWER_OFF);
    const double timeout = YAML::LoadFile(root + "/config/g1.yaml")["behavior_manager"]["safety"]
        ["driver_state_timeout_s"].as<double>();
    std::this_thread::sleep_for(std::chrono::duration<double>(timeout + 0.02));
    if (manager.SeatReady()) throw std::runtime_error("stale feedback accepted");
    manager.SetSensorData(sensor);
    if (manager.SeatReady()) throw std::runtime_error("repeated timestamp refreshed readiness");
    robot_base::Command stale;
    stale.key = 1;
    stale.seat_request_sequence = 10;
    manager.SetCommand(stale);
    manager.Step(0.002f, 0.02f);
    if (manager.GetOutput().enable || manager.CurrentState() != State::POWER_OFF)
        throw std::runtime_error("stale feedback allowed power-up");
    step(0, State::POWER_OFF, 9);
    if (manager.SeatReady()) throw std::runtime_error("older release cleared the current refusal");
    step(0, State::POWER_OFF, 10);
    if (!manager.SeatReady()) throw std::runtime_error("fresh feedback did not restore readiness");
    for (int i = 0; i < 10; ++i) step(1, State::POWER_OFF, 10);
    // Out-of-range starts stay disabled, including a stale request after repositioning.
    for (const auto &tilt : {std::array<double, 2>{0, -1.01}, {0, 0.71}, {0.71, 0}}) {
        sensor.rpy = {tilt[0], tilt[1], 0};
        step(0, State::POWER_OFF);
        if (manager.SeatReady()) throw std::runtime_error("tilted startup advertised as ready");
        step(1, State::POWER_OFF);
        sensor.rpy = {0, 0, 0};
        step(1, State::POWER_OFF);
        step(4, State::POWER_OFF);  // An unrelated key does not release the refused request.
        step(1, State::POWER_OFF);
        // Neither a sensor-only tick nor a timeout-generated neutral command
        // releases a held key. The same request can arrive again on reconnect.
        for (bool timeout : {false, true}) {
            sensor.time += 0.002;
            manager.SetSensorData(sensor);
            if (timeout) manager.SetCommand({}, false);
            manager.Step(0.002f, 0.02f);
            if (manager.SeatReady() || manager.GetOutput().enable || manager.CurrentState() != State::POWER_OFF)
                throw std::runtime_error("a tick without operator input rearmed seated power-up");
            step(1, State::POWER_OFF);
        }
    }
    const auto seated = YAML::LoadFile(root + "/config/seat.yaml")["initial"].as<std::vector<double>>();
    sensor.joint_pos = seated;
    sensor.rpy[1] = -0.953;  // Most reclined restart seen in the captured feedback.
    step(0, State::POWER_OFF);
    if (!manager.SeatReady()) throw std::runtime_error("seated damping did not rearm");
    step(1, State::DAMP, 11);
    step(0, State::DAMP);
    if (manager.SeatReady() || manager.GetOutput().kp[0] != 0 || manager.GetOutput().kd[0] != 20)
        throw std::runtime_error("expected manual damping only");
    step(4, State::DAMP, 12);
    sensor.rpy = {0.40, -0.66, 0};
    step(4, State::DAMP);  // Held HOME must not engage while being repositioned.
    waitReady(State::DAMP);
    step(4, State::DAMP, 12);
    sensor.rpy = {0, 0, 0};
    sensor.joint_pos.assign(29, 0);
    step(robot_base::kCommandSuspendedStartup, State::DAMP);
    if (!manager.SeatedStartup()) throw std::runtime_error("startup changed while powered");
    step(4, State::DAMP);  // Straight legs cannot start a seated HOME.
    step(0, State::DAMP);
    sensor.joint_pos = seated;
    sensor.gyro[0] = 0.5;
    step(4, State::DAMP);
    sensor.gyro[0] = 0;
    step(4, State::DAMP);  // Held request does not recover automatically.
    waitReady(State::DAMP);
    // The pelvis can rock back while the thighs remain supported. Permit
    // the slow HOME blend here but require the nominal posture before rising.
    sensor.rpy = {0.40, -0.66, 0};
    sensor.joint_pos[0] = -0.64;
    sensor.joint_pos[6] = -0.65;
    step(4, State::HOME, 13);
    if (manager.GetOutput().kp[0] != 0 || manager.GetOutput().target_pos[0] != sensor.joint_pos[0])
        throw std::runtime_error("recovery did not start from measured hip at zero stiffness");
    for (int i = 0; i < 2600; ++i) step(0, State::HOME);
    if (manager.SeatReady()) throw std::runtime_error("relaxed pose incorrectly allowed rise");
    step(2, State::HOME, 14);
    sensor.rpy = {0, 0, 0};
    sensor.joint_pos = seated;
    for (int i = 0; i < 160; ++i) step(2, State::HOME);  // No delayed rise after settling.
    step(0, State::HOME);
    step(2, State::HOME, 14);
    // Match the pre-RL continuity check at the G1 control period with ideal tracking.
    auto follow = [&](int key, State state) {
        step(key, state);
        const auto &target = manager.GetOutput().target_pos;
        for (size_t i = 0; i < target.size(); ++i) {
            const double delta = target[i] - sensor.joint_pos[i];
            if (!std::isfinite(delta) || std::abs(delta) >= 0.01)
                throw std::runtime_error("discontinuous seat target at joint " + std::to_string(i));
            sensor.joint_vel[i] = delta / 0.002;
            sensor.joint_pos[i] = target[i];
        }
    };
    follow(2, State::ZERO);
    for (int i = 0; i < 3200; ++i) follow(0, State::ZERO);
    if (!manager.SeatReady()) throw std::runtime_error("standing feedback rejected");
    step(4, State::ZERO);  // Generic HOME must not initiate a descent.
    follow(robot_base::kCommandSitDown, State::HOME);
    for (int i = 0; i < 3300; ++i) follow(0, State::HOME);
    if (manager.CurrentInteractionStatus().progress < 1) throw std::runtime_error("return to seat incomplete");
    follow(2, State::ZERO);
    for (int i = 0; i < 3200; ++i) follow(0, State::ZERO);
    step(3, State::RL);
    step(1, State::DAMP);
    // Leaving RL invalidates the policy runtime. Even with a valid seated
    // posture, HOME must be requested again after asynchronous preparation.
    sensor.joint_pos = seated;
    step(4, State::DAMP);
    waitReady(State::DAMP);
    step(4, State::HOME);
    step(1, State::DAMP);
    if (!manager.SeatedStartup()) throw std::runtime_error("lost explicit seat selection");
    step(-1, State::POWER_OFF);
    step(robot_base::kCommandSuspendedStartup, State::POWER_OFF);
    if (manager.SeatedStartup()) throw std::runtime_error("suspended selection failed");
    step(1, State::DAMP);
    step(4, State::HOME);
    step(-1, State::POWER_OFF);
    step(robot_base::kCommandSeatedStartup, State::POWER_OFF);
    step(1, State::DAMP);
    expectPitchFault(-1.01);
}
}  // namespace

int main(int argc, char **argv) {
    if (argc == 3 && std::string(argv[2]) == "--startup") {
        TestStartup(argv[1], false);
        for (int interrupt : {1, -1, 0}) TestStartup(argv[1], true, interrupt);
        return 0;
    }
    if (argc != 2) return 2;
    const std::string root = argv[1];
    const auto config = YAML::LoadFile(root + "/config/g1.yaml");
    const auto seat = YAML::LoadFile(root + "/config/seat.yaml");
    const auto limits = config["behavior_manager"]["safety"];
    // World coordinates are an offline drift measurement only. The controller cannot see the stool.
    const double window[] = {0, 0, seat["height"].as<double>(), 0.045, 0.030, 0.017};
    const auto joints = seat["initial"].as<std::vector<double>>();
    const auto scene = root + "/resources/xml/scene_seat.xml";
    char error[1024] = {};
    std::unique_ptr<mjModel, decltype(&mj_deleteModel)> model(
        mj_loadXML(scene.c_str(), nullptr, error, sizeof(error)), mj_deleteModel);
    if (!model || model->nu != static_cast<int>(joints.size())) {
        std::cerr << "Invalid launch seat model or profile: " << error << '\n';
        return 1;
    }
    const int box = mj_name2id(model.get(), mjOBJ_GEOM, "flight_case");
    const int support = mj_name2id(model.get(), mjOBJ_EQUALITY, "startup_support");
    if (box < 0 || support < 0 || !model->eq_active0[support] ||
        std::abs(model->geom_pos[3 * box + 2] + model->geom_size[3 * box + 2] - 0.37) > 1e-6)
        throw std::runtime_error("expected 370 mm case and initial torso support");
    model->opt.timestep = config["simulation"]["mujoco"]["sim_dt"].as<double>();
    model->opt.disableflags |= mjDSBL_ACTUATION;
    std::unique_ptr<mjData, decltype(&mj_deleteData)> data(mj_makeData(model.get()), mj_deleteData);
    data->qpos[2] = seat["height"].as<double>();
    for (int i = 0; i < model->nu; ++i) {
        const int joint = model->actuator_trnid[2 * i];
        data->qpos[model->jnt_qposadr[joint]] = joints[i];
    }

    // The original scene passed short smoke tests but fell before the operator connected at 158 s.
    const auto duration = std::lround(300.0 / model->opt.timestep);
    for (long step = 1; step <= duration; ++step) {
        mj_step(model.get(), data.get());
        if (step % 100 != 0 || data->time < 5) continue;
        double r[9];
        mju_quat2Mat(r, data->qpos + 3);
        bool ready = std::abs(std::atan2(r[7], r[8])) < limits["max_roll"].as<double>() &&
            std::abs(std::asin(-r[6])) < limits["max_pitch"].as<double>() &&
            std::abs(std::atan2(r[3], r[0])) < 0.10 &&
            std::hypot(data->qvel[0], data->qvel[1]) < 0.10;
        for (int i = 0; i < 3; ++i)
            ready = ready && std::abs(data->qpos[i] - window[i]) < window[3 + i];
        if (!ready) {
            std::cerr << "Lost seat alignment at " << data->time << " s, pelvis: "
                << data->qpos[0] << ", " << data->qpos[1] << ", " << data->qpos[2] << '\n';
            return 1;
        }
    }
    std::cout << "Supported pose remained aligned for " << data->time << " s\n";
}
