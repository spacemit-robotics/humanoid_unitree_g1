/**
 * Copyright (C) 2026 SpacemiT (Hangzhou) Technology Co. Ltd.
 * SPDX-License-Identifier: Apache-2.0
 *
 * @file test_seat.cpp
 * @brief Measure passive drift of an unpowered G1 on the simulated launch seat.
 */

#include <cmath>
#include <iostream>
#include <memory>
#include <string>
#include <vector>

#include <mujoco/mujoco.h>
#include <yaml-cpp/yaml.h>

int main(int argc, char **argv) {
    if (argc != 2) return 2;
    const std::string root = argv[1];
    const auto config = YAML::LoadFile(root + "/config/g1.yaml");
    const auto seat = YAML::LoadFile(root + "/config/seat_sim.yaml");
    const auto limits = config["behavior_manager"]["safety"];
    // World coordinates are an offline drift measurement only. The controller cannot see the stool.
    const double window[] = {0.005, 0, 0.454, 0.045, 0.030, 0.017};
    const auto joints = seat["initial"].as<std::vector<double>>();
    const auto scene = root + "/resources/xml/scene_seat.xml";
    char error[1024] = {};
    std::unique_ptr<mjModel, decltype(&mj_deleteModel)> model(
        mj_loadXML(scene.c_str(), nullptr, error, sizeof(error)), mj_deleteModel);
    if (!model || model->nu != static_cast<int>(joints.size())) {
        std::cerr << "Invalid launch seat model or profile: " << error << '\n';
        return 1;
    }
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
    std::cout << "Unpowered seat remained aligned for " << data->time << " s\n";
}
