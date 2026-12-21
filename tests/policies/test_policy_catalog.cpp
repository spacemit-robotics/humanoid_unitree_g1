/**
 * Copyright (C) 2026 SpacemiT (Hangzhou) Technology Co. Ltd.
 * SPDX-License-Identifier: Apache-2.0
 * @file test_policy_catalog.cpp
 * @brief Load every configured policy and validate its native observation/action contract.
 */
#include <algorithm>
#include <cmath>
#include <iostream>
#include <set>
#include <stdexcept>
#include <string>
#include <vector>

#include <yaml-cpp/yaml.h>

#include "policy_adapter/policy_adapter.h"
#include "rl_service.h"
#include "robot_base.h"

namespace {
void CheckBfmCatalog(const robot_base::YamlFile &yaml,
    const behavior_manager::policy_adapter::Config &protocol) {
    using Env = robot_base::RuntimeEnvironment;
    const std::string base = "rl_policy.onnx_infer.policies.bfm_zero";
    const auto policy = robot_base::EnvironmentSet::FromYaml(yaml, base + ".enabled_in");
    const auto catalog = yaml.Read<std::string>(base + ".policy_adapter.catalog").value();
    const auto names = yaml.Read<std::vector<std::string>>(catalog + ".action_names").value();
    const std::set<std::string> actions(names.begin(), names.end());
    const std::set<std::string> simulation_only = {
        "reward_move-ego-90-0p3_0", "reward_spin-arms-5-l-l_0", "walk3_subject3_9044",
        "fallAndGetUp1_subject4_2193", "fallAndGetUp1_subject4_2230", "ground_goal", "fallAndGetUp1_subject4_3350"};
    if (!policy.Allows(Env::SIMULATION) || !policy.Allows(Env::REAL))
        throw std::runtime_error("BFM-Zero must be selectable in both environments");
    if (protocol.bfm_zero.sim_only_actions != simulation_only ||
        names.size() != 18 || actions.size() != 18 || actions.count("natural_stand") ||
        !std::includes(actions.begin(), actions.end(), simulation_only.begin(), simulation_only.end()) ||
        actions.count("reward_move-ego-0-0_0") || actions.count("tracking_walk"))
        throw std::runtime_error("Unexpected BFM-Zero action menu");
    for (const auto &name : actions) {
        const auto enabled = robot_base::EnvironmentSet::FromYaml(yaml, catalog + ".actions." + name + ".enabled_in");
        const bool shared = !simulation_only.count(name);
        if (!enabled.Allows(Env::SIMULATION) || enabled.Allows(Env::REAL) != shared ||
            enabled.Allows(Env::UNKNOWN) != shared)
            throw std::runtime_error("Unexpected BFM-Zero action availability: " + name);
    }
}

void CheckBfmActions(behavior_manager::policy_adapter::PolicyAdapter &adapter,
    const behavior_manager::policy_adapter::Config &protocol,
    robot_base::RobotData r, rl_policy::PolicyExecutor &executor) {
    using Op = robot_base::InteractionRequest::Operation;
    using Phase = robot_base::InteractionStatus::Phase;
    using Env = robot_base::RuntimeEnvironment;
    r.environment = Env::SIMULATION;
    adapter.HandleInteractionRequest({1, Op::START, "missing_goal"}, 0.0);
    if (adapter.GetInteractionStatus().request_accepted ||
        adapter.GetInteractionStatus().phase != Phase::REJECTED)
        throw std::runtime_error("Unknown action was not rejected");
    uint64_t sequence = 2;
    for (const auto &entry : protocol.reference_motion_catalog.actions) {
        adapter.HandleInteractionRequest({sequence++, Op::START, entry.name}, 0.0);
        if (!adapter.GetInteractionStatus().request_accepted)
            throw std::runtime_error("Ordinary simulation rejected configured action: " + entry.name);
        adapter.PrepareInputs(r, 0.0, executor);
        const bool exclusive = protocol.bfm_zero.sim_only_actions.count(entry.name) != 0;
        if (adapter.SimulationActionLimits().has_value() != exclusive)
            throw std::runtime_error("Incorrect simulation attitude limits: " + entry.name);
    }
    adapter.HandleInteractionRequest({sequence++, Op::START, "dance1_subject3_4024"}, 5.0);
    adapter.PrepareInputs(r, 6.5, executor);
    const auto halfway = adapter.GetInteractionStatus();
    if (!halfway.request_accepted || halfway.phase != Phase::PLAYING || halfway.progress != 0.5)
        throw std::runtime_error("Incorrect progress for timed arm goal");
    adapter.PrepareInputs(r, 8.0, executor);
    const auto done = adapter.GetInteractionStatus();
    if (done.phase != Phase::FINISHED || done.progress != 1 || done.action != "dance1_subject3_4024")
        throw std::runtime_error("Timed arm goal did not finish");
    adapter.HandleInteractionRequest({sequence++, Op::START, "ground_goal"}, 9.0);
    adapter.PrepareInputs(r, 28.8, executor);
    if (adapter.GetInteractionStatus().phase != Phase::HOLDING)
        throw std::runtime_error("Ground goal timed out");
    adapter.HandleInteractionRequest({sequence++, Op::START, "missing_goal"}, 28.9);
    if (adapter.GetInteractionStatus().request_accepted || !adapter.SimulationActionLimits())
        throw std::runtime_error("Rejected request changed the active ground goal");
    adapter.HandleInteractionRequest({sequence++, Op::CANCEL, ""}, 29.0);
    r.rpy[1] = 1.0;
    adapter.PrepareInputs(r, 29.1, executor);
    if (adapter.GetInteractionStatus().action != "ground_goal" ||
        adapter.GetInteractionStatus().phase != Phase::BLEND_OUT || !adapter.SimulationActionLimits())
        throw std::runtime_error("Ground recovery lost its simulation limits");
    adapter.HandleInteractionRequest({sequence++, Op::START, "dance1_subject3_4024"}, 29.2);
    if (adapter.GetInteractionStatus().request_accepted)
        throw std::runtime_error("Shared action started during recovery");
    r.rpy[1] = 0;
    adapter.PrepareInputs(r, 29.3, executor);
    adapter.PrepareInputs(r, 29.9, executor);
    if (adapter.SimulationActionLimits() || adapter.GetInteractionStatus().phase != Phase::FINISHED)
        throw std::runtime_error("Standby retained simulation limits");
    adapter.HandleInteractionRequest({sequence++, Op::START, "dance1_subject3_4024"}, 30.0);
    adapter.HandleInteractionRequest({sequence++, Op::CANCEL, ""}, 31.0);
    adapter.PrepareInputs(r, 34.0, executor);
    const auto status = adapter.GetInteractionStatus();
    if (!status.request_accepted || status.phase != Phase::FINISHED || status.action != "dance1_subject3_4024")
        throw std::runtime_error("Missing cancellation acknowledgement for active goal");
    r.rpy[1] = 1.0;
    adapter.HandleInteractionRequest({sequence++, Op::START, "ground_goal"}, 35.0);
    adapter.PrepareInputs(r, 35.0, executor);
    adapter.HandleInteractionRequest({sequence++, Op::CANCEL, ""}, 36.0);
    adapter.HandleInteractionRequest({sequence++, Op::CANCEL, ""}, 41.0);
    adapter.PrepareInputs(r, 43.1, executor);
    if (adapter.SimulationActionLimits()) throw std::runtime_error("Recovery deadline was extended");
    r.rpy[1] = 0;
    adapter.HandleInteractionRequest({sequence++, Op::START, "reward_spin-arms-5-l-l_0"}, 44.0);
    adapter.PrepareInputs(r, 44.1, executor);
    if (!adapter.SimulationActionLimits()) throw std::runtime_error("Missing timed simulation limits");
    adapter.PrepareInputs(r, 47.0, executor);
    if (adapter.SimulationActionLimits() || adapter.GetInteractionStatus().phase != Phase::FINISHED)
        throw std::runtime_error("Timed goal retained simulation limits");
    for (auto env : {Env::UNKNOWN, Env::REAL}) {
        r.environment = env;
        adapter.Reset(r);
        adapter.HandleInteractionRequest({sequence++, Op::START, "ground_goal"}, 0.0);
        adapter.PrepareInputs(r, 0.0, executor);
        if (adapter.SimulationActionLimits()) throw std::runtime_error("Non-simulation attitude override");
    }
}
}  // namespace

int main(int argc, char **argv) {
    if (argc != 2) return 2;
    try {
        const auto yaml = robot_base::YamlFile::Load(argv[1]);
        const auto root = yaml.ToAbsPath(yaml.Read<std::string>("robot_base.robot_dir").value());
        const auto policies = YAML::LoadFile(argv[1])["rl_policy"]["onnx_infer"]["policies"];
        for (const auto &entry : policies) {
            if (!entry.second["model_path"]) continue;
            const auto name = entry.first.as<std::string>();
            const auto config = rl_policy::LoadPolicyConfigFromYaml(argv[1], name, root);
            const auto adapter_config = behavior_manager::policy_adapter::LoadConfig(argv[1], name, root);
            if (adapter_config.HasPerception()) {
                std::cout << "SKIP " << name << ": requires a live perception stream\n";
                continue;
            }
            auto adapter = adapter_config.Enabled()
                ? behavior_manager::policy_adapter::Create(adapter_config, config.exec_cfg) : nullptr;
            rl_policy::PolicyExecutor policy;
            policy.Init(config.exec_cfg);
            auto robot = robot_base::RobotData::Create(29);
            robot.base_quat = {1, 0, 0, 0};
            robot.joint_pos = yaml.Read<std::vector<double>>(
                "rl_policy.onnx_infer.policies." + name + ".zero_target_pos")
                    .value_or(config.exec_cfg.rl_default_pos);
            if (adapter) adapter->Reset(robot);
            Eigen::VectorXf observation;
            std::vector<double> action, target;
            for (int frame = 0; frame < 10; ++frame) {
                const bool bfm = adapter_config.type == "bfm_zero";
                if (bfm) {
                    // Isolated roll impulse and separate pitch control in G1 joint order.
                    robot.joint_vel[13] = frame == 2 ? 4 : 0;
                    robot.joint_vel[14] = frame == 2 ? -2 : 0;
                }
                if (adapter) adapter->PrepareInputs(robot, frame * config.rl_dt, policy);
                auto velocity = robot.joint_vel;
                if (adapter) adapter->FilterObservationVelocity(frame * config.rl_dt, config.rl_dt, velocity);
                policy.AssembleObs(robot.gyro, robot.rpy, 0, 0, 0, robot.joint_pos,
                    velocity, robot.base_quat, {}, config.rl_dt, observation);
                if (bfm) {
                    // The 721-element actor input contains current dq and four newest-first dq frames.
                    const auto roll = [](int t) { return t == 3 ? 2 : (t == 2 || t == 4 ? 1 : 0); };
                    if (observation.size() != 721 || observation[29 + 13] != roll(frame) ||
                        observation[29 + 14] != robot.joint_vel[14])
                        throw std::runtime_error("BFM current joint velocity mismatch");
                    for (int age = 0; age < 4; ++age) {
                        if (observation[337 + 29 * age + 13] != roll(frame - age))
                            throw std::runtime_error("BFM velocity history mismatch");
                    }
                }
                policy.Infer(observation, action);
                if (adapter) adapter->OnAction(action);
                policy.MapActionToTargetPos(action, target);
                if (target.size() != 29 || !observation.allFinite() ||
                    !std::all_of(target.begin(), target.end(), [](double q) { return std::isfinite(q); }))
                    throw std::runtime_error(name + ": invalid observation/target");
            }
            if (adapter && adapter_config.type == "bfm_zero") {
                CheckBfmCatalog(yaml, adapter_config);
                CheckBfmActions(*adapter, adapter_config, robot, policy);
            }
            if (adapter && adapter_config.type == "protomotions") {
                adapter->PreparePolicySwitch(true, 0.2);
                adapter->PrepareInputs(robot, 100000.0, policy);
                if (!adapter->ReadyForPolicySwitch())
                    throw std::runtime_error("reference completion did not permit handoff");
            }
            std::cout << "PASS " << name << " obs=" << observation.size()
                << " action=" << action.size() << " joints=" << target.size() << '\n';
        }
        return 0;
    } catch (const std::exception &error) {
        std::cerr << error.what() << '\n';
        return 1;
    }
}
