cmake_minimum_required(VERSION 3.16)
project(humanoid_unitree_g1)

# Optional K3 microphone for split simulation. The PC and the control process
# have no audio/model dependencies.
find_package(VoiceKit QUIET CONFIG)
if(TARGET VoiceKit::core)
    get_target_property(_voicekit_defs VoiceKit::core INTERFACE_COMPILE_DEFINITIONS)
    if("VK_NATIVE" IN_LIST _voicekit_defs)
        find_package(ALSA REQUIRED)
        find_package(yaml-cpp REQUIRED)
        add_executable(g1_instruction_asr src/g1_instruction_asr.cpp)
        target_compile_features(g1_instruction_asr PRIVATE cxx_std_17)
        target_link_libraries(g1_instruction_asr PRIVATE VoiceKit::core ALSA::ALSA yaml-cpp)
        install(TARGETS g1_instruction_asr RUNTIME DESTINATION bin)
    endif()
endif()

option(G1_INSTALL_MEDIAMTX "Install the gateway for the optional G1 web camera preview" ON)
if(G1_INSTALL_MEDIAMTX)
    include(cmake/InstallMediaMTX.cmake)
endif()

install(PROGRAMS
    scripts/configure_g1_realtime.py
    scripts/install_g1_service.py
    scripts/run_g1.sh
    scripts/g1_policy_preview.py
    scripts/run_camera_gateway.py
    scripts/run_hmi_tui_g1.sh
    scripts/run_driver_g1.sh
    scripts/run_control_g1.sh
    scripts/run_hmi_g1.sh
    scripts/run_vla_g1.sh
    scripts/run_pico_g1.sh
    scripts/start_pico_on_demand.py
    scripts/run_sim2sim_g1.sh
    scripts/download_models_g1.sh
    scripts/g1-agent
    scripts/download_scenes_g1.sh
    scripts/prepare_locomanilab_scene.py
    DESTINATION bin
)

install(FILES services/g1.service.in DESTINATION share/humanoid_unitree_g1)
install(FILES services/70-g1-gamepad-rumble.rules DESTINATION share/humanoid_unitree_g1)

# Optional voice client and local service. Building the controller does not require Python packages.
install(FILES
    integrations/omni_agent/g1_agent.py
    integrations/omni_agent/g1_core.py
    integrations/omni_agent/g1_site.py
    integrations/omni_agent/g1_ctl.py
    integrations/omni_agent/g1_setup.py
    integrations/omni_agent/robot.toml
    integrations/omni_agent/navigation.toml
    integrations/omni_agent/fastdds.xml
    integrations/omni_agent/deepseek.toml
    integrations/omni_agent/body.json
    DESTINATION share/humanoid_unitree_g1/omni_agent)
install(DIRECTORY integrations/omni_agent/g1_runtime DESTINATION share/humanoid_unitree_g1/omni_agent
    FILES_MATCHING PATTERN "*.py" PATTERN "__pycache__" EXCLUDE)
